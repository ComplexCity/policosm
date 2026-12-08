from dataclasses import replace

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString

from policosm.geoFunctions.elevation import FunctionProvider
from policosm.geoNetworks import energy
from policosm.geoNetworks.energy import (CARS, CYCLISTS, WALKERS, Car, Cyclist, Walker, bike_energy, car_energy,
                                         cycling_speed, lcda_power, walk_energy, walking_speed)
from policosm.geoNetworks.grades import add_grades, to_arcs

GRADES = np.array([-0.10, -0.05, 0.0, 0.05, 0.10])


def ramp(grade):
    return FunctionProvider(lambda x, y: 100 + grade * x, crs=2154, name=f"{grade}")


@pytest.fixture
def hill(make_edges):
    """A 200 m street climbing 5 % from u to v, split in both directions."""
    edges = make_edges([(1, 2, [(0, 0), (200, 0)])])
    return to_arcs(add_grades(edges, provider=ramp(0.05), spacing=10, smooth=0, histogram=True))


def test_lcda_reference_values():
    # values of the literature review at 1.35 m/s (Looney et al. 2019)
    np.testing.assert_allclose(lcda_power(1.35, [-0.10, 0.0, 0.10]), [3.09, 4.44, 8.70], atol=0.01)
    assert lcda_power(1.35, 0.9) == pytest.approx(lcda_power(1.35, 0.45))  # clipped to the fitted range


def test_walking_speed_profiles():
    adult, ok = walking_speed(GRADES, "adult")
    assert ok.all()
    assert adult[2] == pytest.approx(1.35)
    assert adult[3] < adult[2] and adult[1] < adult[2] * 1.01  # Wood et al.: slower uphill, ~same downhill
    assert adult[4] == pytest.approx(1.21, abs=0.01)
    older, _ = walking_speed(GRADES, WALKERS["older"])
    assert older[2] == pytest.approx(1.20) and older[4] < 0.8 * adult[4]  # power ceiling binds uphill
    _, frail_ok = walking_speed([0.0, 0.15], "frail")
    assert frail_ok.tolist() == [True, False]  # steeper than its max_grade
    _, wheel_ok = walking_speed([0.05, -0.10], "wheelchair")
    assert wheel_ok.tolist() == [True, False]
    tired = replace(WALKERS["adult"], power_reserve=0.5, min_speed=0.5)
    speed, ok = walking_speed([0.0], tired)
    assert speed[0] < 0.5 and not ok[0]
    with pytest.raises(ValueError):
        walking_speed([0.0], "astronaut")


def test_walk_energy_uphill_and_downhill(hill):
    out = walk_energy(hill)
    up, down = out.iloc[0], out.iloc[1]
    assert up["time"] > down["time"] and up["energy"] > 2 * down["energy"]
    assert up["speed"] == pytest.approx(200 / up["time"])
    assert out["feasible"].all()
    # net cost on the level is about 2.2 J/kg/m for an adult
    flat = walk_energy(hill.drop(columns=[c for c in hill.columns if c.startswith("len_")] + ["climb", "descent"]))
    assert flat["energy"].iloc[0] / 70 / 200 == pytest.approx(2.2, abs=0.05)
    both = walk_energy(out, "older", suffix="_older")
    assert {"time_older", "energy_older", "feasible_older"} <= set(both.columns)
    assert (both["time_older"] > both["time"]).all()


def test_convexity_of_an_up_and_down_street(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (200, 0)])])
    bump = FunctionProvider(lambda x, y: np.where(x < 100, 0.08 * x, 16 - 0.08 * (x - 100)), crs=2154)
    up_down = walk_energy(add_grades(edges, provider=bump, spacing=10, smooth=0, histogram=True))
    flat = walk_energy(add_grades(edges, provider=ramp(0.0), spacing=10, smooth=0, histogram=True))
    assert up_down["energy"].iloc[0] > 1.2 * flat["energy"].iloc[0]  # zero net grade, but costs more


def test_stairs(make_edges):
    steps = make_edges([(1, 2, [(0, 0), (20, 0)], {"highway": "steps"})])
    steps = to_arcs(add_grades(steps, provider=ramp(0.5), spacing=5, smooth=0, histogram=True))
    out = walk_energy(steps)
    up, down = out.iloc[0], out.iloc[1]
    assert up["time"] == pytest.approx(20 / (1.35 * 0.5))
    assert up["energy"] - down["energy"] == pytest.approx(70 * 9.81 * 10 * (1 / 0.24 - 1 / 1.2), rel=1e-6)
    assert not walk_energy(steps, "wheelchair")["feasible"].any()
    carried = bike_energy(steps)
    assert (carried["walked"] == 20).all()
    np.testing.assert_allclose(carried["time"], 2 * out["time"])


def test_cycling_speeds():
    casual = cycling_speed(GRADES, "casual")
    assert casual["speed"].iloc[2] * 3.6 == pytest.approx(20.0, abs=0.5)  # 100 W on the flat
    assert casual["rider_power"].iloc[3] == pytest.approx(170.0)  # 100 W * (1 + 20 * 0.05), capped
    assert casual["walked"].iloc[4]  # +10 %: the bicycle is pushed
    assert casual["speed"].iloc[0] * 3.6 == pytest.approx(25.0)  # braking downhill
    assert casual["rider_power"].iloc[0] == 0.0
    assert not casual["motor_power"].any()
    pedelec = cycling_speed(GRADES, CYCLISTS["pedelec"])
    assert (pedelec["speed"].iloc[2:] > casual["speed"].iloc[2:]).all()
    assert pedelec["speed"].iloc[2] * 3.6 < 25.0  # assistance cut off at 25 km/h
    assert pedelec["motor_power"].max() <= 250.0
    assert not pedelec["walked"].any()
    single = cycling_speed(0.0, Cyclist(power=200.0))
    assert len(single) == 1 and single["speed"].iloc[0] > casual["speed"].iloc[2]


def test_bike_energy(hill):
    out = bike_energy(hill)
    up, down = out.iloc[0], out.iloc[1]
    assert up["time"] > 2 * down["time"] and up["energy"] > down["energy"]
    assert out["battery"].eq(0).all() and out["walked"].eq(0).all()
    # climbing 10 m costs at least m g h / (eta GE) of metabolic energy
    assert up["energy"] > 96 * 9.81 * 10 / 0.93 / 0.20
    e_bike = bike_energy(hill, "pedelec", suffix="_e")
    assert (e_bike["battery_e"] > 0).iloc[0] and e_bike["time_e"].iloc[0] < up["time"]
    assert e_bike["energy_e"].iloc[0] < up["energy"]
    steep = bike_energy(to_arcs(add_grades(hill.iloc[:1].drop(columns=["edge", "forward"]), provider=ramp(0.12),
                                           spacing=10, smooth=0, histogram=True)))
    assert steep["walked"].iloc[0] == pytest.approx(200.0)


def street(grade=0.0, length=1000.0, speed_kmh=30.0, delay=30.0):
    df = gpd.GeoDataFrame({"u": [1], "v": [2], "speed_kmh": [speed_kmh], "delay": [delay],
                           "climb": [max(grade, 0) * length], "descent": [max(-grade, 0) * length]},
                          geometry=[LineString([(0, 0), (length, 0)])], crs=2154)
    return df.assign(time=length / (speed_kmh / 3.6) + delay)


def test_car_calibration_on_a_flat_street():
    # 1 km at 30 km/h with 1.5 red lights: French fleet values
    petrol = car_energy(street(), "petrol", co2_scope="ttw")
    assert 140 < petrol["co2"].iloc[0] < 185 and 6 < petrol["fuel"].iloc[0] * 100 < 9
    diesel = car_energy(street(), "diesel", co2_scope="ttw")
    assert 130 < diesel["co2"].iloc[0] < 175
    wtw = car_energy(street(), "petrol")
    assert wtw["co2"].iloc[0] / petrol["co2"].iloc[0] == pytest.approx(2.70 / 2.20)
    ev = car_energy(street(), "electric")
    assert 0.09 < ev["energy"].iloc[0] / 3.6e6 < 0.16  # kWh/km
    assert ev["co2"].iloc[0] < 5 and "fuel" not in ev.columns


def test_car_grades_and_regeneration():
    flat, up, down = (car_energy(street(g), "petrol") for g in (0.0, 0.05, -0.05))
    assert up["energy"].iloc[0] > 2 * flat["energy"].iloc[0]
    assert down["energy"].iloc[0] < flat["energy"].iloc[0]
    assert (up["energy"].iloc[0] + down["energy"].iloc[0]) > 2 * flat["energy"].iloc[0]  # not offset
    assert down["wheel_energy"].iloc[0] < 0
    ev_down = car_energy(street(-0.05, delay=0.0), CARS["electric"])
    assert ev_down["energy"].iloc[0] < 0  # regenerative braking
    no_regen = car_energy(street(-0.05, delay=0.0), replace(CARS["electric"], regen=0.0))
    assert no_regen["energy"].iloc[0] > 0
    stops = car_energy(street(delay=60.0), "petrol", suffix="_jam")
    assert stops["energy_jam"].iloc[0] > flat["energy"].iloc[0]


def test_car_energy_computes_travel_time(grid_edges):
    out = car_energy(grid_edges, "diesel", directed=False)
    assert {"time", "speed_kmh", "delay", "energy", "fuel", "co2"} <= set(out.columns)
    assert (out["co2"] > 0).all()
    with pytest.raises(ValueError):
        car_energy(street(), "petrol", co2_scope="lifecycle")
    with pytest.raises(ValueError):
        car_energy(street(), Car(engine="hydrogen"))
    with pytest.raises(ValueError):
        car_energy(street(), "tank")


def test_profiles_and_exports():
    assert set(WALKERS) == {"adult", "older", "frail", "child", "wheelchair"}
    assert all(isinstance(p, Walker) for p in WALKERS.values())
    assert set(CYCLISTS) >= {"casual", "commuter", "pedelec"}
    import policosm.geoNetworks as gn

    assert gn.energy is energy


def test_edges_without_highway_column(hill):
    plain = hill.drop(columns=["highway"])
    assert walk_energy(plain)["feasible"].all()
    assert bike_energy(plain)["walked"].eq(0).all()


def test_feasibility_tolerance_and_bins(make_edges):
    edges = make_edges([(1, 2, [(0, 0), (100, 0)])])
    # 5 m at 30 %: tolerated by default, not with a zero tolerance
    kerb = FunctionProvider(lambda x, y: np.where(x < 95, 0.0, 0.3 * (x - 95)), crs=2154)
    graded = add_grades(edges, provider=kerb, spacing=5, smooth=0, histogram=True)
    assert walk_energy(graded, "wheelchair")["feasible"].all()
    assert not walk_energy(graded, replace(WALKERS["wheelchair"], tolerance=0.0))["feasible"].any()
    # 9 % lies in the 6-10 % bin: accepted for an 8 % limit with the histogram, refused at 11 %
    for grade, ok in ((0.09, True), (0.11, False)):
        hist = add_grades(edges, provider=ramp(grade), spacing=10, smooth=0, histogram=True)
        assert walk_energy(hist, "wheelchair")["feasible"].iloc[0] == ok
    # without the histogram the true grade is used
    plain = add_grades(edges, provider=ramp(0.09), spacing=10, smooth=0)
    assert not walk_energy(plain, "wheelchair")["feasible"].iloc[0]
