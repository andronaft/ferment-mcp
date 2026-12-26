"""Control values from the Ferment app's own tests (test/calc_test.dart, test/ideas10_backsweeten_test.dart) and the
site's mead ABV calculator, through the MCP client the way ChatGPT or Claude would call the tools.
Run: python -m unittest discover tests"""
import asyncio
import unittest

from ferment_mcp import core as c


def call(tool, args):
    from mcp import Client

    from ferment_mcp import server

    async def run():
        async with Client(server.server) as client:
            return await client.call_tool(tool, args)

    r = asyncio.run(run())
    return (not r.is_error, r.structured_content if not r.is_error else r.content[0].text)


class Core(unittest.TestCase):
    def test_gravity_scales(self):
        # calc_test.dart "Brix/Plato to SG" and "SG to Plato (ASBC)".
        self.assertEqual(c.degrees_to_sg(0), 1.0)
        self.assertAlmostEqual(c.degrees_to_sg(12), 1.0484, delta=0.0001)
        self.assertAlmostEqual(c.degrees_to_sg(24), 1.1014, delta=0.0005)
        self.assertAlmostEqual(c.sg_to_degrees(1.050), 12.39, delta=0.02)
        self.assertAlmostEqual(c.sg_to_degrees(1.100), 23.8, delta=0.1)
        sg = 1.000
        while sg <= 1.150:  # "round trip stays within a gravity point"
            self.assertAlmostEqual(c.degrees_to_sg(c.sg_to_degrees(sg)), sg, delta=0.0005)
            sg += 0.005

    def test_refractometer_and_temperature(self):
        # calc_test.dart "hydrometer reads low when warm" and "refractometer with alcohol (Terrill cubic)".
        self.assertAlmostEqual(c.temperature_corrected(1.050, 100, 60), 1.0561, delta=0.0002)
        self.assertLess(c.temperature_corrected(1.050, 50, 60), 1.050)
        self.assertAlmostEqual(c.refractometer_fg(12, 6), 1.0114, delta=0.0002)

    def test_sugar_points(self):
        # calc_test.dart "points per pound per gallon" and "honey for a 1.100 mead in 4 L".
        gallon, pound = c.LITRES_PER_GALLON, c.KG_PER_LB
        for key, ppg in (("table", 46), ("corn", 42), ("honey", 35)):
            self.assertAlmostEqual(c.points_added(c.SUGARS[key], pound, gallon), ppg, places=9)
        self.assertAlmostEqual(c.mass_for_points(c.SUGARS["honey"], 100, 4), 1.369, delta=0.002)

    def test_priming_core(self):
        # calc_test.dart "residual CO2 from temperature" and "table sugar for 5 gallons at 2.5 volumes, 68 °F".
        self.assertAlmostEqual(c.residual_co2(68), 0.86, delta=0.005)
        self.assertAlmostEqual(c.priming_grams(c.SUGARS["table"], 5 * c.LITRES_PER_GALLON, 2.5, 68), 119, delta=1.5)
        self.assertEqual(c.priming_grams(c.SUGARS["table"], 20, 1.0, 40), 0)


class Tools(unittest.TestCase):
    def test_abv_standard_and_hall(self):
        # calc_test.dart "standard formula" / "alternate (Hall) formula": 1.110 → 1.000 = 14.44 % and 15.85 %.
        ok, r = call("calculate_abv_from_gravity", {"original_gravity": 1.110, "final_gravity": 1.000})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["abv_percent"], 14.44, delta=0.01)
        self.assertAlmostEqual(r["abv_hall_percent"], 15.85, delta=0.02)
        self.assertEqual(r["apparent_attenuation_percent"], 100)
        self.assertIn("sack", r["mead_strength"])
        self.assertIn("utm_source=mcp", r["more"]["web_calculator"])

    def test_abv_site_example_and_points(self):
        # Site worked example: mead 1.100 → 1.010 = 11.8 % standard, 12.9 % Hall; "1100" reads as 1.100 like the app.
        ok, r = call("calculate_abv_from_gravity", {"original_gravity": 1100, "final_gravity": 1.010})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["abv_percent"], 11.8, delta=0.05)
        self.assertAlmostEqual(r["abv_hall_percent"], 12.9, delta=0.05)
        self.assertIn("semi-sweet", r["mead_sweetness"])

    def test_abv_refractometer(self):
        # Terrill: 12 → 6 °Bx at WCF 1.04 gives FG 1.0114 (calc_test.dart).
        ok, r = call("calculate_abv_from_gravity", {"original_gravity": 12, "final_gravity": 6,
                                                    "instrument": "refractometer"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["final_gravity_sg"], 1.0114, delta=0.0002)
        self.assertAlmostEqual(r["original_gravity_sg"], c.degrees_to_sg(12 / 1.04), places=4)

    def test_abv_refractometer_out_of_range(self):
        # gravity.dart refractometerInRange: a strong mead, 30 → 10 °Bx, would read 0.977 and be bottled early.
        ok, msg = call("calculate_abv_from_gravity", {"original_gravity": 30, "final_gravity": 10,
                                                      "instrument": "refractometer"})
        self.assertFalse(ok, msg)
        self.assertIn("hydrometer", msg)

    def test_convert_and_temperature(self):
        ok, r = call("convert_gravity_reading", {"value": 1.050, "sample_temperature": 100, "temperature_unit": "F"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["specific_gravity"], 1.0561, delta=0.0002)
        self.assertEqual(r["measured_sg"], 1.05)
        ok, r = call("convert_gravity_reading", {"value": 12, "unit": "brix"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["specific_gravity"], 1.0484, delta=0.0001)

    def test_honey_for_mead(self):
        # calc_test.dart: honey for a 1.100 mead in 4 L is 1.369 kg.
        ok, r = call("calculate_honey_for_target_gravity", {"batch_volume": 4, "target_gravity": 1.100})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["sugar_needed"]["grams"], 1369, delta=2)
        # One pound of honey in one gallon adds 35 points.
        ok, r = call("calculate_honey_for_target_gravity", {"batch_volume": 1, "volume_unit": "gal",
                                                            "sugar_amount": 1, "mass_unit": "lb"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["new_gravity_sg"], 1.035, places=4)

    def test_dilution(self):
        # Craft Beer & Brewing: 10 L at 1.120 to 1.100 → 12 L, so 2 L of water.
        ok, r = call("calculate_honey_for_target_gravity", {"batch_volume": 10, "start_gravity": 1.120,
                                                            "target_gravity": 1.100})
        self.assertTrue(ok, r)
        self.assertEqual(r["mode"], "water_to_dilute")
        self.assertAlmostEqual(r["water_to_add_litres"], 2, places=3)

    def test_priming(self):
        ok, r = call("calculate_priming_sugar", {"volume": 5, "volume_unit": "gal", "warmest_temperature": 68,
                                                 "temperature_unit": "F"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["sugar_for_batch"]["grams"], 119, delta=1.5)
        self.assertAlmostEqual(r["residual_co2_volumes"], 0.86, delta=0.005)
        # calc_test.dart: corn sugar and honey need more than table sugar.
        g = {s: call("calculate_priming_sugar", {"volume": 20, "warmest_temperature": 20, "sugar": s})[1]
             ["sugar_for_batch"]["grams"] for s in ("table", "corn", "honey")}
        self.assertLess(g["table"], g["corn"])
        self.assertLess(g["corn"], g["honey"])

    def test_backsweetening(self):
        # ideas10_backsweeten_test.dart: 1.000 → 1.010 in 19 L is 495 g table sugar, 650 g honey; alive → don't bottle.
        ok, r = call("calculate_backsweetening_sugar", {"current_gravity": 1.000, "target_gravity": 1.010,
                                                        "volume": 19, "sugar": "table"})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["sugar_to_add"]["grams"], 495, delta=1)
        self.assertGreater(r["co2_if_it_ferments_volumes"], 5.5)
        self.assertEqual(r["verdict"], "dont_bottle")
        ok, r = call("calculate_backsweetening_sugar", {"current_gravity": 1.000, "target_gravity": 1.010,
                                                        "volume": 19, "yeast_stopped": True})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["sugar_to_add"]["grams"], 650, delta=1)
        self.assertEqual(r["verdict"], "stopped_ok")
        ok, r = call("calculate_backsweetening_sugar", {"current_gravity": 1.012, "target_gravity": 1.010,
                                                        "volume": 19})
        self.assertEqual(r["verdict"], "nothing_to_add")

    def test_limits(self):
        for args in ({"original_gravity": float("inf"), "final_gravity": 1.0},
                     {"original_gravity": float("nan"), "final_gravity": 1.0},
                     {"original_gravity": 1e12, "final_gravity": 1.0},
                     {"original_gravity": 1.050},
                     {"original_gravity": 1.010, "final_gravity": 1.050}):
            ok, _ = call("calculate_abv_from_gravity", args)
            self.assertFalse(ok, args)
        ok, msg = call("calculate_abv_from_gravity", {"original_gravity": 1.5, "final_gravity": 1.0})
        self.assertFalse(ok)
        self.assertIn("outside", msg)  # the reason reaches the model, not just "Error executing tool"
        ok, msg = call("convert_gravity_reading", {"value": 1.050, "unit": "brix"})
        self.assertFalse(ok)
        self.assertIn("specific gravity", msg)
        ok, msg = call("calculate_honey_for_target_gravity", {"batch_volume": 4})
        self.assertFalse(ok)
        self.assertIn("target_gravity", msg)
        for args in ({"volume": 0, "warmest_temperature": 20}, {"volume": 1e9, "warmest_temperature": 20},
                     {"volume": 20, "warmest_temperature": 90}, {"volume": 20, "warmest_temperature": 20,
                                                                 "target_co2_volumes": float("inf")}):
            ok, _ = call("calculate_priming_sugar", args)
            self.assertFalse(ok, args)


if __name__ == "__main__":
    unittest.main()
