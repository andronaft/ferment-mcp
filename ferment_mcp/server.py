"""Ferment MCP: mead, cider and homebrew fermentation math as a read-only MCP server (Python MCP SDK 2.x).

    pip install -r requirements.txt && python server.py      # http://127.0.0.1:8000/mcp
    python server.py --stdio                                 # for Claude Desktop, Cursor and other local clients
The Dre Dev MCP host imports this package next to the other apps' servers and mounts build_app() at /ferment.

Pure arithmetic on the user's numbers: nothing is stored, nothing is logged with the inputs, nothing is sent anywhere.
"""
import os
import sys
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import core as c
from .links import AppLinks, WEBSITE_URL, app_links

MAX_VOLUME = 1e5  # litres or gallons: far above any home or craft batch, low enough that no call can strain anything
MAX_MASS = 1e6  # in the chosen unit
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def _ro(title: str) -> ToolAnnotations:
    """READ_ONLY with the tool's title: directories (Claude's) read annotations.title."""
    return READ_ONLY.model_copy(update={"title": title})
GravityUnit = Literal["sg", "brix", "plato"]
SugarKind = Literal["honey", "table", "corn"]
VolumeUnit = Literal["L", "gal"]
TempUnit = Literal["C", "F"]
ESTIMATE = "Estimates from published formulas, not a lab measurement: check with a hydrometer."

server = MCPServer(
    name="ferment",
    title="Ferment: Mead, Cider & Homebrew Calculator",
    version="0.1.0",
    website_url=WEBSITE_URL,
    instructions=(
        "Fermentation math for mead, cider, wine, kombucha and beer, the same formulas as the Ferment app: ABV from "
        "original and final gravity (standard and Hall formulas, refractometer correction), SG / Brix / Plato "
        "conversion with hydrometer temperature correction, honey or sugar for a target original gravity, priming "
        "sugar for bottle carbonation, and backsweetening sugar with the CO2 it would make in the bottle. Ask the user "
        "for a missing gravity, batch volume or temperature instead of assuming one, and say which unit you used. "
        "All results are estimates from published formulas: tell the user to confirm with a hydrometer, and never to "
        "bottle sugar into a drink whose gravity has not held for 3 days or whose yeast is not stopped, because "
        "bottles can burst."
    ),
)


def _sg(value: float, unit: str, what: str) -> float:
    if c.looks_like_sg(value, unit):
        raise ToolError(f"{what} {value:g} looks like a specific gravity, not °{unit.capitalize()}: "
                        f"give it with the unit 'sg'.")
    sg = c.parse_gravity(value, unit)
    if sg is None:
        raise ToolError(f"{what} {value:g} is outside the readings that occur: SG 0.980–1.200 "
                        f"(or 980–1200), Brix/Plato −5.3 to 45.")
    return sg


def _litres(volume: float, unit: str) -> float:
    return volume * c.LITRES_PER_GALLON if unit == "gal" else volume


def _temp_f(t: float, unit: str) -> float:
    return t if unit == "F" else c.c_to_f(t)


class Mass(BaseModel):
    grams: float
    ounces: float
    pounds: float
    teaspoons: float | None = Field(None, description="Level US teaspoons (USDA weights), for small amounts")


def _mass(grams: float, sugar: c.Sugar | None = None, spoons: bool = False) -> Mass:
    return Mass(grams=round(grams, 1), ounces=round(grams / c.GRAMS_PER_OZ, 2),
                pounds=round(grams / 1000 / c.KG_PER_LB, 3),
                teaspoons=round(grams / sugar.teaspoon_g, 2) if spoons and sugar else None)


# ------------------------------------------------------------------ ABV

class AbvResult(BaseModel):
    original_gravity_sg: float
    final_gravity_sg: float
    abv_percent: float = Field(description="Standard formula, (OG − FG) × 131.25")
    abv_hall_percent: float = Field(description="Michael Hall's formula (Zymurgy 1995), closer for strong meads/wines")
    apparent_attenuation_percent: float
    original_brix: float
    final_brix: float
    mead_sweetness: str = Field(description="By final gravity, BJCP mead guideline ranges")
    mead_strength: str = Field(description="By standard ABV, BJCP mead guideline ranges")
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="ABV from original and final gravity (mead, cider, wine, beer)", annotations=_ro("ABV from original and final gravity (mead, cider, wine, beer)"))
def calculate_abv_from_gravity(
    original_gravity: float = Field(ge=-10, le=1200, allow_inf_nan=False,
                                    description="OG before the yeast: 1.100 (SG), 1100, or degrees Brix/Plato"),
    final_gravity: float = Field(ge=-10, le=1200, allow_inf_nan=False,
                                 description="Current or final gravity, same unit as original_gravity"),
    gravity_unit: GravityUnit = Field("sg", description="sg, brix or plato (hydrometer); ignored for refractometer"),
    instrument: Literal["hydrometer", "refractometer"] = Field(
        "hydrometer", description="refractometer: both readings are °Brix from a refractometer, and the final one "
                                  "is corrected for alcohol (Terrill)"),
    wort_correction_factor: float = Field(c.DEFAULT_WCF, ge=0.9, le=1.2, allow_inf_nan=False,
                                          description="Refractometer WCF, 1.04 typical"),
) -> AbvResult:
    """Alcohol by volume (ABV) of mead, cider, wine, kombucha or beer from the original gravity (OG) and final gravity
    (FG), in specific gravity, °Brix or °Plato. Gives the standard homebrew formula ABV = (OG − FG) × 131.25, Michael
    Hall's alternate formula (Zymurgy 1995) that reads higher and is closer for strong meads and wines, apparent
    attenuation, and the BJCP mead class (dry / semi-sweet / sweet; hydromel / standard / sack). With a refractometer,
    the final Brix reading is corrected for alcohol with Sean Terrill's cubic formula and the wort correction factor."""
    warnings: list[str] = []
    if instrument == "refractometer":
        if not 0 < original_gravity < 45:
            raise ToolError("A refractometer original reading must be between 0 and 45 °Brix.")
        if final_gravity <= 0 or final_gravity > original_gravity:
            raise ToolError("The current refractometer reading must be above 0 and not above the original °Brix.")
        og = c.refractometer_og(original_gravity, wort_correction_factor)
        fg = c.refractometer_fg(original_gravity, final_gravity, wort_correction_factor)
        if not c.refractometer_in_range(og, fg):
            raise ToolError("No estimate for these readings. Sean Terrill fitted this correction on beers that started "
                            "at 1.036–1.106 and finished at 1.007–1.022 (73–91 % apparent attenuation). Outside that "
                            "it can be far off, also too low, so it isn't shown. Take a hydrometer reading.")
        warnings.append("Refractometer FG uses Sean Terrill's correction, fitted on beer: for cider and mead treat it "
                        "as an estimate and check with a hydrometer.")
        method = ("OG = SG of (Brix ÷ WCF); FG by Terrill's cubic fit (2011) from both Brix readings; ABV = "
                  "(OG − FG) × 131.25 and Hall's formula.")
    else:
        og = _sg(original_gravity, gravity_unit, "original_gravity")
        fg = _sg(final_gravity, gravity_unit, "final_gravity")
        if gravity_unit != "sg":
            warnings.append("Once fermentation starts, alcohol skews refractometer readings: a Brix final gravity is "
                            "only right from a hydrometer. For a refractometer use instrument='refractometer'.")
        method = ("Brix/Plato → SG by the Lyons equation; ABV = (OG − FG) × 131.25 (Brewer's Friend); Hall = "
                  "76.08 × (OG − FG) ÷ (1.775 − OG) × (FG ÷ 0.794).")
    if fg > og:
        raise ToolError("The final gravity is higher than the original. Check the readings (or the order).")
    abv = c.abv_standard(og, fg)
    return AbvResult(
        original_gravity_sg=round(og, 4), final_gravity_sg=round(fg, 4),
        abv_percent=round(abv, 2), abv_hall_percent=round(c.abv_alternate(og, fg), 2),
        apparent_attenuation_percent=round(c.apparent_attenuation(og, fg), 1),
        original_brix=round(c.sg_to_degrees(og), 1), final_brix=round(c.sg_to_degrees(fg), 1),
        mead_sweetness=c.mead_sweetness(fg), mead_strength=c.mead_strength(abv),
        warnings=warnings + [ESTIMATE], method=method, more=app_links("abv"),
    )


# ------------------------------------------------------------------ conversion and temperature correction

class GravityReading(BaseModel):
    specific_gravity: float
    brix: float
    plato: float
    gravity_points: float
    potential_abv_percent: float = Field(description="If it ferments down to 1.000: (SG − 1.000) × 131.25")
    measured_sg: float | None = Field(None, description="The reading as taken, before the temperature correction")
    temperature_correction_sg: float | None = None
    note: str
    more: AppLinks


@server.tool(title="Convert SG, Brix and Plato, with hydrometer temperature correction", annotations=_ro("Convert SG, Brix and Plato, with hydrometer temperature correction"))
def convert_gravity_reading(
    value: float = Field(ge=-10, le=1200, allow_inf_nan=False, description="The reading: 1.050 SG, 1050, or degrees"),
    unit: GravityUnit = "sg",
    sample_temperature: float | None = Field(None, ge=-50, le=250, allow_inf_nan=False,
                                             description="Temperature of the hydrometer sample, to correct the "
                                                         "reading (hydrometers read low when warm)"),
    temperature_unit: TempUnit = "C",
    hydrometer_calibration: Literal["60F", "68F"] = Field(
        "60F", description="Calibration temperature printed on the hydrometer: 60 °F (15.6 °C) or 68 °F (20 °C)"),
) -> GravityReading:
    """Convert a gravity reading between specific gravity (SG), degrees Brix and degrees Plato, with gravity points
    and potential alcohol (the ABV if it ferments dry to 1.000). Optionally corrects a hydrometer reading taken warm
    or cold to its calibration temperature (60 °F / 15.6 °C or 68 °F / 20 °C) with the Brewer's Friend polynomial
    CG = MG × f(T reading) ÷ f(T calibration). Brix/Plato to SG uses the Lyons equation, SG to Plato the ASBC
    polynomial; Brix and Plato agree to the first decimal at brewing gravities."""
    sg = _sg(value, unit, "value")
    measured = None
    delta = None
    if sample_temperature is not None:
        tf = _temp_f(sample_temperature, temperature_unit)
        if not 32 < tf < 212:
            raise ToolError("The sample temperature must be above freezing and below boiling.")
        measured = sg
        sg = c.temperature_corrected(sg, tf, 60.0 if hydrometer_calibration == "60F" else 68.0)
        delta = round(sg - measured, 4)
    deg = c.sg_to_degrees(sg)
    return GravityReading(
        specific_gravity=round(sg, 4), brix=round(deg, 1), plato=round(deg, 1),
        gravity_points=round(c.points(sg), 1),
        potential_abv_percent=round(min(max(c.abv_standard(sg, 1.0), 0), 100), 1),
        measured_sg=None if measured is None else round(measured, 4), temperature_correction_sg=delta,
        note="Brix and Plato both measure sugar by weight and agree to the first decimal at brewing gravities. "
             "Refractometer readings after fermentation starts need an alcohol correction (calculate_abv_from_gravity "
             "with instrument='refractometer').",
        more=app_links("convert"),
    )


# ------------------------------------------------------------------ honey / sugar for a target gravity

class SugarForGravity(BaseModel):
    mode: str = Field(description="sugar_for_target, water_to_dilute or gravity_from_amount")
    sugar: str
    batch_volume_litres: float
    start_gravity_sg: float
    sugar_needed: Mass | None = None
    water_to_add_litres: float | None = Field(None, description="When the target is below the start: water, not sugar")
    water_to_add_gallons: float | None = None
    new_gravity_sg: float | None = None
    points_added: float | None = None
    potential_abv_percent: float = Field(description="If the must ferments down to 1.000")
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="Honey or sugar for a target original gravity (mead, cider, wine)", annotations=_ro("Honey or sugar for a target original gravity (mead, cider, wine)"))
def calculate_honey_for_target_gravity(
    batch_volume: float = Field(gt=0, le=MAX_VOLUME, allow_inf_nan=False,
                                description="Final volume in the fermenter, with the honey or sugar in it"),
    volume_unit: VolumeUnit = Field("L", description="L or gal (US gallons)"),
    target_gravity: float | None = Field(None, ge=-10, le=1200, allow_inf_nan=False,
                                         description="Original gravity wanted, e.g. 1.100 for a ~13 % mead"),
    start_gravity: float = Field(1.0, ge=-10, le=1200, allow_inf_nan=False,
                                 description="Juice or must before the addition; 1.000 for plain water (traditional "
                                             "mead)"),
    gravity_unit: GravityUnit = "sg",
    sugar: SugarKind = Field("honey", description="honey (35 PPG), table sugar (46) or corn sugar (42)"),
    sugar_amount: float | None = Field(None, gt=0, le=MAX_MASS, allow_inf_nan=False,
                                       description="Instead of a target: an amount of honey/sugar, to get the "
                                                   "gravity it gives"),
    mass_unit: Literal["kg", "lb", "g", "oz"] = Field("kg", description="Unit of sugar_amount"),
) -> SugarForGravity:
    """How much honey per gallon (or per litre) a mead needs for a target original gravity, or table sugar / corn
    sugar for a cider or wine: kg = points × US gallons ÷ PPG × 0.4536, with honey at 35 gravity points per pound per
    gallon (Ken Schramm, The Compleat Meadmaker), table sugar 46 and corn sugar 42. The start can be plain water
    (1.000) or a juice. A target below the start gives the water to dilute instead (gravity points × volume stay the
    same). Or give an amount of honey/sugar to get the new gravity and potential ABV."""
    litres = _litres(batch_volume, volume_unit)
    s = c.SUGARS[sugar]
    start = _sg(start_gravity, gravity_unit, "start_gravity")
    warnings = ["Honey varies (about 35 points per pound per gallon): check the gravity after mixing."
                if sugar == "honey" else "Check the gravity after mixing."]
    method = (f"points = PPG × lb ÷ US gal, {s.name} {s.ppg:g} PPG; the volume is the final volume, with the "
              f"sugar in it.")
    if sugar_amount is not None:
        if target_gravity is not None:
            raise ToolError("Give target_gravity or sugar_amount, not both.")
        kg = sugar_amount * {"kg": 1.0, "g": 0.001, "lb": c.KG_PER_LB, "oz": c.GRAMS_PER_OZ / 1000}[mass_unit]
        gained = c.points_added(s, kg, litres)
        new = start + gained / 1000
        return SugarForGravity(
            mode="gravity_from_amount", sugar=s.name, batch_volume_litres=round(litres, 3),
            start_gravity_sg=round(start, 4), new_gravity_sg=round(new, 4), points_added=round(gained, 1),
            potential_abv_percent=round(max(c.abv_standard(new, 1.0), 0), 1),
            warnings=warnings + (["Above 1.200 is beyond what yeast ferments or a hydrometer reads."]
                                 if new > 1.2 else []),
            method=method, more=app_links("sugar"))
    if target_gravity is None:
        raise ToolError("Give target_gravity (the OG you want) or sugar_amount (what you add).")
    target = _sg(target_gravity, gravity_unit, "target_gravity")
    water = c.dilution_water(start, target, litres)
    potential = round(max(c.abv_standard(target, 1.0), 0), 1)
    if water > 0:
        return SugarForGravity(
            mode="water_to_dilute", sugar=s.name, batch_volume_litres=round(litres, 3),
            start_gravity_sg=round(start, 4), water_to_add_litres=round(water, 3),
            water_to_add_gallons=round(water / c.LITRES_PER_GALLON, 3), new_gravity_sg=round(target, 4),
            potential_abv_percent=potential,
            warnings=["The target is below the start: water brings it down, not sugar. Stir well, then measure the "
                      "gravity again before adding the yeast."],
            method="Final volume = volume × start points ÷ target points (Craft Beer & Brewing dilution).",
            more=app_links("sugar"))
    if target <= start:
        raise ToolError("The target is not above the starting gravity: no sugar needed.")
    kg = c.mass_for_points(s, c.points(target) - c.points(start), litres)
    return SugarForGravity(
        mode="sugar_for_target", sugar=s.name, batch_volume_litres=round(litres, 3),
        start_gravity_sg=round(start, 4), sugar_needed=_mass(kg * 1000), new_gravity_sg=round(target, 4),
        points_added=round(c.points(target) - c.points(start), 1), potential_abv_percent=potential,
        warnings=warnings, method=method, more=app_links("sugar"))


# ------------------------------------------------------------------ priming sugar

class PrimingResult(BaseModel):
    sugar: str
    sugar_for_batch: Mass
    sugar_per_bottle: Mass
    bottle_size_ml: float
    residual_co2_volumes: float = Field(description="CO2 still dissolved from fermentation at the warmest temperature")
    target_co2_volumes: float
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="Priming sugar for bottle carbonation (cider, mead, beer)", annotations=_ro("Priming sugar for bottle carbonation (cider, mead, beer)"))
def calculate_priming_sugar(
    volume: float = Field(gt=0, le=MAX_VOLUME, allow_inf_nan=False, description="Volume going into bottles"),
    volume_unit: VolumeUnit = "L",
    warmest_temperature: float = Field(ge=-50, le=250, allow_inf_nan=False,
                                       description="The warmest the drink got after fermentation ended: it sets "
                                                   "how much CO2 is still dissolved"),
    temperature_unit: TempUnit = "C",
    target_co2_volumes: float = Field(2.5, gt=0, le=10, allow_inf_nan=False,
                                      description="Volumes of CO2: 1.5 light, 2.5 sparkling, 3.0 lively"),
    sugar: SugarKind = Field("table", description="table sugar, corn sugar (dextrose) or honey"),
    bottle_size_ml: float = Field(500, gt=0, le=20000, allow_inf_nan=False,
                                  description="For the amount per bottle (330, 355 = 12 oz, 500, 750)"),
) -> PrimingResult:
    """Priming sugar for bottle conditioning cider, mead, beer or wine to a target carbonation in volumes of CO2:
    grams = (target volumes − residual CO2) × 1.977 g/L ÷ (g CO2 per g sugar) × litres. Residual CO2 comes from the
    warmest temperature after fermentation, 3.0378 − 0.050062·T + 0.00026555·T² (°F, Zymurgy 1995). CO2 yield by
    Gay-Lussac's equation: sucrose 0.514 g/g, dextrose monohydrate 0.444 g/g, honey (82 % sugars, USDA) 0.401 g/g.
    Gives the total, the amount per bottle and level teaspoons. Not for kombucha F2."""
    tf = _temp_f(warmest_temperature, temperature_unit)
    if not 20 < tf < 110:
        raise ToolError("The warmest temperature must be between −6 °C and 43 °C (20–110 °F).")
    litres = _litres(volume, volume_unit)
    s = c.SUGARS[sugar]
    grams = c.priming_grams(s, litres, target_co2_volumes, tf)
    residual = c.residual_co2(tf)
    warnings = ["Prime only a finished drink: the gravity must stay the same for 3 days. Leftover sugar plus "
                "priming sugar can burst bottles."]
    if target_co2_volumes > c.HIGH_PRESSURE:
        warnings.append("Above 3 volumes, use bottles rated for high pressure, such as champagne bottles.")
    if grams <= 0:
        warnings.append(f"No sugar needed: the drink already holds about {residual:.2f} volumes of CO2.")
    warnings.append("Kombucha F2 carbonates from the sugar left in the tea plus the fruit or juice added, so this "
                    "formula doesn't apply to it.")
    return PrimingResult(
        sugar=s.name, sugar_for_batch=_mass(grams, s, spoons=True),
        sugar_per_bottle=_mass(grams / litres * bottle_size_ml / 1000, s, spoons=True),
        bottle_size_ml=bottle_size_ml, residual_co2_volumes=round(residual, 2),
        target_co2_volumes=target_co2_volumes, warnings=warnings,
        method="(target − residual) × 1.977 g/L CO2 ÷ CO2 per gram of sugar × litres; residual CO2 from the warmest "
               "temperature (Zymurgy 1995, matches BYO's priming chart).",
        more=app_links("priming"))


# ------------------------------------------------------------------ backsweetening

class SweeteningResult(BaseModel):
    sugar: str
    sugar_to_add: Mass
    co2_if_it_ferments_volumes: float = Field(description="Volumes of CO2 this sugar makes in the bottle if the "
                                                          "yeast is alive")
    total_co2_if_it_ferments_volumes: float = Field(description="Plus the CO2 already dissolved")
    bottle_rating_volumes: float | None
    verdict: str = Field(description="dont_bottle, stopped_ok or nothing_to_add")
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="Backsweetening: honey or sugar to sweeten a finished cider or mead", annotations=_ro("Backsweetening: honey or sugar to sweeten a finished cider or mead"))
def calculate_backsweetening_sugar(
    current_gravity: float = Field(ge=-10, le=1200, allow_inf_nan=False,
                                   description="Gravity of the finished drink now, e.g. 0.998"),
    target_gravity: float = Field(ge=-10, le=1200, allow_inf_nan=False,
                                  description="Sweetness wanted, e.g. 1.010 semi-sweet, 1.025 sweet"),
    volume: float = Field(gt=0, le=MAX_VOLUME, allow_inf_nan=False),
    volume_unit: VolumeUnit = "L",
    gravity_unit: GravityUnit = "sg",
    sugar: SugarKind = "honey",
    yeast_stopped: bool = Field(False, description="True when stabilised (potassium sorbate with sulfite) or "
                                                   "pasteurised"),
    warmest_temperature: float = Field(20, ge=-50, le=250, allow_inf_nan=False,
                                       description="Warmest since fermentation ended, for the CO2 already dissolved"),
    temperature_unit: TempUnit = "C",
    bottle_type: Literal["beer", "belgian_500ml", "belgian_750ml", "other"] = Field(
        "beer", description="Crown-cap beer bottle (3 vol.), Belgian/champagne 500 ml (4) or 750 ml (5.5)"),
    bottle_rating_volumes: float | None = Field(None, gt=0, le=20, allow_inf_nan=False,
                                                description="For bottle_type=other: the maker's rating"),
) -> SweeteningResult:
    """Backsweetening a finished cider, mead or wine: grams of honey, table sugar or corn sugar that raise the gravity
    from now to a target (points × US gallons ÷ PPG; honey 35, sucrose 46, dextrose 42), and how many volumes of CO2
    that sugar makes in a sealed bottle if the yeast is still alive (Gay-Lussac: half the sugar becomes CO2), against
    what the bottle is rated for (beer bottles 3 volumes, Belgian/champagne 4–5.5). Without stabilising (potassium
    sorbate together with sulfite) or pasteurising, the verdict is: don't bottle it."""
    now = _sg(current_gravity, gravity_unit, "current_gravity")
    target = _sg(target_gravity, gravity_unit, "target_gravity")
    tf = _temp_f(warmest_temperature, temperature_unit)
    if not 20 < tf < 110:
        raise ToolError("The warmest temperature must be between −6 °C and 43 °C (20–110 °F).")
    litres = _litres(volume, volume_unit)
    s = c.SUGARS[sugar]
    limit = c.BOTTLE_LIMITS.get(bottle_type) if bottle_type != "other" else bottle_rating_volumes
    grams = c.sweetening_grams(s, now, target, litres)
    gas = c.co2_from_sugar(s, grams, litres)
    dissolved = c.residual_co2(tf)
    warnings: list[str] = []
    if grams <= 0:
        verdict = "nothing_to_add"
        warnings.append("The drink is already at or above the target gravity.")
    elif yeast_stopped:
        verdict = "stopped_ok"
        warnings.append(f"Counted as not fermenting because the yeast is marked as stopped. If it is alive after "
                        f"all, this sugar alone makes about {gas:.1f} volumes of CO2 in the bottle.")
    else:
        verdict = "dont_bottle"
        warnings.append(f"Don't bottle it. The yeast isn't marked as stopped, so this sugar would ferment in the "
                        f"bottle and alone make about {gas:.1f} volumes of CO2 on top of what is there."
                        + (f" The bottle is rated for {limit:g}." if limit else ""))
    if grams > 0:
        warnings.append("Stop the yeast before you sweeten: potassium sorbate together with sulfite (SO2) in a "
                        "finished, clear drink, or pasteurising. Doses depend on pH and alcohol: take them from the "
                        "product label. Heating sealed or already fizzy bottles can make them burst.")
        warnings.append("The volume the sugar itself adds is left out, so a big addition lands a little below the "
                        "target: taste and measure before bottling.")
    return SweeteningResult(
        sugar=s.name, sugar_to_add=_mass(grams), co2_if_it_ferments_volumes=round(gas, 2),
        total_co2_if_it_ferments_volumes=round(dissolved + gas, 2), bottle_rating_volumes=limit, verdict=verdict,
        warnings=warnings,
        method="g = (target − now) × 1000 points × US gal ÷ PPG × 453.6; CO2 volumes = g × CO2 per gram ÷ L ÷ 1.977; "
               "bottle ratings as sellers state them for new bottles.",
        more=app_links("backsweeten"))


# Plain-text routes next to /mcp: the OpenAI domain check and a health check for the proxy and uptime monitors.
from starlette.requests import Request
from starlette.responses import PlainTextResponse


@server.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_apps_challenge(request: Request) -> PlainTextResponse:
    token = os.environ.get("OPENAI_APPS_CHALLENGE", "").strip()
    return PlainTextResponse(token, status_code=200 if token else 404)


@server.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def build_app():
    """PUBLIC_HOST (e.g. mcp.zhukovskyi.space) is the Host the proxy passes; other hosts are refused (DNS rebinding
    protection). Without it only localhost works."""
    from mcp.server.transport_security import TransportSecuritySettings

    port = os.environ.get("PORT", "8000")
    hosts = ["127.0.0.1", f"127.0.0.1:{port}", "localhost", f"localhost:{port}"]
    origins = ["https://chatgpt.com", "https://chat.openai.com", "https://platform.openai.com", "https://claude.ai"]
    origins += [o.strip() for o in os.environ.get("EXTRA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    public = os.environ.get("PUBLIC_HOST", "").strip()
    if public:
        hosts.append(public)
        origins.append(f"https://{public}")
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    app = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                     host=os.environ.get("HOST", "127.0.0.1"),
                                     streamable_http_path=os.environ.get("MCP_PATH", "/mcp"))
    return NoStreamOnGet(app)  # .app is the inner Starlette app; the multi-server host starts its lifespan


class NoStreamOnGet:
    """Stateless JSON server: GET on the MCP path answers 405 at once instead of holding an event stream open."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"].rstrip("/").endswith("/mcp"):
            await PlainTextResponse("MCP endpoint: send JSON-RPC with POST.", status_code=405,
                                    headers={"Allow": "POST"})(scope, receive, send)
            return
        await self.app(scope, receive, send)


def main():
    if "--stdio" in sys.argv:
        server.run("stdio")
    else:
        import uvicorn

        uvicorn.run(build_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                    proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=True)
