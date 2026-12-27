"""Fermentation math: a Python port of the Ferment app's calculators (lib/calc/gravity.dart, sugar.dart,
bottling.dart, units.dart; Dart → Python).

Every formula is the one the app uses, with the app's constants; the app lists the source of each in docs/SOURCES.md
(numbers in brackets below). Pure functions, no I/O.
"""

# ------------------------------------------------------------------ units (exact definitions)

LITRES_PER_GALLON = 3.785411784
KG_PER_LB = 0.45359237
GRAMS_PER_OZ = 28.349523125
LITRES_PER_US_FL_OZ = 0.0295735295625


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


def f_to_c(f: float) -> float:
    return (f - 32) * 5 / 9


# ------------------------------------------------------------------ gravity

DEFAULT_WCF = 1.04


def degrees_to_sg(degrees: float) -> float:
    """Degrees Brix or Plato to specific gravity (Lyons equation, Brewer's Friend) [1]."""
    return 1 + degrees / (258.6 - (degrees / 258.2) * 227.1)


def sg_to_degrees(sg: float) -> float:
    """Specific gravity to degrees Plato, ASBC polynomial [2]; also used for Brix."""
    return -616.868 + 1111.14 * sg - 630.272 * sg * sg + 135.997 * sg * sg * sg


def points(sg: float) -> float:
    """Gravity points: 1.050 is 50."""
    return (sg - 1) * 1000


def abv_standard(og: float, fg: float) -> float:
    """(OG − FG) × 131.25 [3]."""
    return (og - fg) * 131.25


def abv_alternate(og: float, fg: float) -> float:
    """Michael L. Hall, Zymurgy 1995: closer for strong meads and wines [4]."""
    return (76.08 * (og - fg) / (1.775 - og)) * (fg / 0.794)


def apparent_attenuation(og: float, fg: float) -> float:
    return 0.0 if og <= 1 else (og - fg) / (og - 1) * 100


def _hydrometer_f(t: float) -> float:
    return 1.00130346 - 0.000134722124 * t + 0.00000204052596 * t * t - 0.00000000232820948 * t * t * t


def temperature_corrected(sg: float, reading_f: float, calibration_f: float) -> float:
    """A hydrometer reading taken at reading_f, corrected to the calibration temperature (both °F) [6]."""
    return sg * (_hydrometer_f(reading_f) / _hydrometer_f(calibration_f))


def refractometer_og(brix: float, wcf: float = DEFAULT_WCF) -> float:
    """Refractometer before fermentation: Brix ÷ wort correction factor, then to SG [7]."""
    return degrees_to_sg(brix / wcf)


def refractometer_fg(original_brix: float, current_brix: float, wcf: float = DEFAULT_WCF) -> float:
    """Sean Terrill's cubic fit from the original and current Brix readings, once alcohol is present [8]."""
    o = original_brix / wcf
    f = current_brix / wcf
    return (1.0 - 0.0044993 * o + 0.011774 * f + 0.00027581 * o * o - 0.0012717 * f * f
            - 0.0000072800 * o * o * o + 0.000063293 * f * f * f)


def refractometer_in_range(og: float, fg: float) -> bool:
    """Inside the beers Terrill fitted his cubic on: OG 1.036–1.106, FG 1.007–1.022, apparent attenuation 73–91 %
    (seanterrill.com, read 2026-12-13). Outside it the cubic runs away, also too low (30 → 10 °Bx reads 0.977), and
    a gravity that reads too low gets a batch bottled early. Half a hydrometer mark of slack, as in the app."""
    adf = apparent_attenuation(og, fg)
    return 1.0355 <= og <= 1.1065 and 1.0065 <= fg <= 1.0225 and 72.5 <= adf <= 91.5


def dilution_water(sg: float, target: float, litres: float) -> float:
    """Litres of water that bring litres at sg down to target: gravity points × volume stay the same [35]."""
    if litres <= 0 or target <= 1 or target >= sg:
        return 0.0
    return litres * (points(sg) / points(target) - 1)


def parse_gravity(value: float, unit: str) -> float | None:
    """The app's parseGravity on a number: SG 0.980–1.200 (980–1200 means the same), degrees −5.3 to 45.
    None outside those ranges."""
    if unit == "sg":
        if 980 <= value <= 1200:
            value = value / 1000
        return value if 0.98 <= value <= 1.2 else None
    if value < -5.3 or value > 45:
        return None
    return degrees_to_sg(value)


def looks_like_sg(value: float, unit: str) -> bool:
    """A specific gravity given while °Bx or °P is picked (the app's looksLikeSg, for numbers): 0.98–1.2 with
    two or more decimals, or a whole number 980–1200. Read as degrees it would be almost no sugar."""
    if unit == "sg":
        return False
    return (0.98 <= value <= 1.2 and round(value, 1) != value) or (980 <= value <= 1200 and value == int(value))


# ------------------------------------------------------------------ sugar, honey, priming

CO2_MOLAR = 44.01


class Sugar:
    def __init__(self, key: str, name: str, ppg: float, co2_per_gram: float, teaspoon_g: float):
        self.key, self.name, self.ppg, self.co2_per_gram, self.teaspoon_g = key, name, ppg, co2_per_gram, teaspoon_g


SUGARS = {
    # Sucrose: 46 points per pound per gallon [9]; 342.30 g/mol, 4 CO2 after hydrolysis.
    "table": Sugar("table", "table sugar (sucrose)", 46, 4 * CO2_MOLAR / 342.30, 4.2),
    # Dextrose monohydrate (corn sugar), 198.17 g/mol: 42 points per pound per gallon [9].
    "corn": Sugar("corn", "corn sugar (dextrose)", 42, 2 * CO2_MOLAR / 198.17, 3.15),
    # About 35 points per pound per gallon (Schramm) [10]; 82.12 % sugars (USDA) fermented as glucose/fructose [14].
    "honey": Sugar("honey", "honey", 35, 0.8212 * 2 * CO2_MOLAR / 180.16, 7.0),
}


def points_added(sugar: Sugar, kg: float, litres: float) -> float:
    """Gravity points kg of sugar adds to litres (the final volume) [9]."""
    return 0.0 if litres <= 0 else sugar.ppg * (kg / KG_PER_LB) / (litres / LITRES_PER_GALLON)


def mass_for_points(sugar: Sugar, pts: float, litres: float) -> float:
    """Kilograms of sugar that raise litres by pts gravity points."""
    return 0.0 if pts <= 0 else (pts * (litres / LITRES_PER_GALLON) / sugar.ppg) * KG_PER_LB


GRAMS_PER_VOLUME = 1.977  # g of CO2 in 1 L at one volume (0 °C, 1 atm) [12]
HIGH_PRESSURE = 3.0


def residual_co2(temp_f: float) -> float:
    """CO2 still dissolved after fermentation, in volumes, from the warmest temperature reached (°F) [11]."""
    return 3.0378 - 0.050062 * temp_f + 0.00026555 * temp_f * temp_f


def priming_grams(sugar: Sugar, litres: float, target_volumes: float, temp_f: float) -> float:
    missing = target_volumes - residual_co2(temp_f)
    if missing <= 0 or litres <= 0:
        return 0.0
    return missing * GRAMS_PER_VOLUME / sugar.co2_per_gram * litres


# ------------------------------------------------------------------ bottling and sweetening

REAL_SHARE = 0.82  # share of an apparent drop that is extract really fermented [20]
GRAMS_PER_DEGREE = 5.0  # g/L CO2 per °P of real extract fermented [20]
NOTHING = 0.05  # less than this in the bottle reads as nothing

# Volumes of CO2 sellers rate new bottles for [22].
BOTTLE_LIMITS = {"beer": 3.0, "belgian_500ml": 4.0, "belgian_750ml": 5.5}


def co2_from_gravity(now: float, end: float) -> float:
    """Volumes of CO2 made in the bottle when the gravity goes from now down to end [20]."""
    degrees = sg_to_degrees(now) - sg_to_degrees(end)
    return 0.0 if degrees <= 0 else GRAMS_PER_DEGREE * REAL_SHARE * degrees / GRAMS_PER_VOLUME


def co2_from_sugar(sugar: Sugar, grams: float, litres: float) -> float:
    """Volumes of CO2 grams of sugar make in litres when all of it ferments [12][13]."""
    return 0.0 if grams <= 0 or litres <= 0 else grams * sugar.co2_per_gram / litres / GRAMS_PER_VOLUME


def sweetening_grams(sugar: Sugar, now: float, target: float, litres: float) -> float:
    """Grams of sugar that raise litres from gravity now to target; the volume the sugar adds is left out."""
    if litres <= 0 or target <= now:
        return 0.0
    return mass_for_points(sugar, (target - now) * 1000, litres) * 1000


# ------------------------------------------------------------------ mead classes (BJCP, as on the site's calculator)

def mead_sweetness(fg: float) -> str:
    if fg < 1.010:
        return "dry (BJCP 0.990–1.010)"
    if fg < 1.025:
        return "semi-sweet (BJCP 1.010–1.025)"
    if fg <= 1.050:
        return "sweet (BJCP 1.025–1.050)"
    return "above the BJCP sweet range (over 1.050)"


def mead_strength(abv: float) -> str:
    if abv < 3.5:
        return "below the BJCP hydromel range (under 3.5 %)"
    if abv < 7.5:
        return "hydromel (BJCP 3.5–7.5 %)"
    if abv < 14.0:
        return "standard (BJCP 7.5–14 %)"
    if abv <= 18.0:
        return "sack (BJCP 14–18 %)"
    return "above the BJCP sack range (over 18 %)"
