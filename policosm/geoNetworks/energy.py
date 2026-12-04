"""
Energy, speed and emissions of walking, cycling and driving on graded streets.

Energy is computed for every arc from physics or physiology; speed comes from observed behaviour, bounded by what
a person can sustain (see ``reports/Energy based travel models with elevation.md`` for the sources):

* **walking** (:func:`walk_energy`): level speed of the profile scaled by the slope curve of Wood et al. (2023,
  7,636 GPS tracks on paved roads), capped where the metabolic power it needs (LCDA equation, Looney et al. 2019)
  exceeds the profile's ceiling. Energy is the net metabolic cost (LCDA power minus standing, times time). Steps
  cost the climb at 24 % efficiency and the descent at 120 % (Minetti et al. 2002).
* **cycling** (:func:`bike_energy`): power balance of Martin et al. (1998), solved for speed. Riders push harder
  uphill (``power * (1 + climb_factor * grade)``, capped at ``max_power``), stop pedalling downhill once the bike
  rolls faster than their flat speed, brake at ``descent_speed`` and walk the bike below ``walk_below``. E-bikes
  add an assistance motor (EU pedelec: at most 250 W, cut off at 25 km/h). Metabolic energy is pedalling work over
  a 20 % gross efficiency; the battery energy is the motor work over 80 %.
* **driving** (:func:`car_energy`): speed and junction delays from
  :func:`~policosm.geoNetworks.travel_time.car_travel_time` (grades do not slow cars down); road-load energy at
  the wheels, plus the kinetic energy lost at every stop, turned into fuel (petrol, diesel) or battery energy
  (electric, with regenerative braking) and CO2.

The arcs need the terrain of :func:`~policosm.geoNetworks.grades.add_grades`; an undirected edge table must first be
split into both directions with :func:`~policosm.geoNetworks.grades.to_arcs`. Energies are in joules for the whole
arc and depend on the direction of travel.

Many coefficients are engineering defaults rather than measured values: profiles are dataclasses, change any field
with :func:`dataclasses.replace`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping

import geopandas as gpd
import numpy as np
import pandas as pd

from policosm.geoNetworks.convert import validate_edges
from policosm.geoNetworks.grades import BIN_GRADES, GRADE_BINS, grade_sections

__all__ = [
    "GRAVITY", "AIR_DENSITY", "Walker", "Cyclist", "Car", "WALKERS", "CYCLISTS", "CARS",
    "lcda_power", "walking_speed", "cycling_speed", "walk_energy", "bike_energy", "car_energy",
]

GRAVITY = 9.81
AIR_DENSITY = 1.2

#: metabolic power of standing still (W/kg), subtracted to get net walking costs (LCDA)
STANDING_POWER = 1.44


@dataclass(frozen=True)
class Walker:
    """
    A walking profile.

    Attributes
    ----------
    speed : float
        Level speed (m/s), Bohannon & Andrews (2011) by age.
    mass : float
        Body mass (kg).
    cost_factor : float
        Metabolic cost relative to a young adult (older adults spend about 20 % more).
    power_reserve : float
        The walker keeps up at most ``power_reserve`` times the metabolic power of level walking; a climb needing
        more slows them down (about 1.8 for an adult: 8 W/kg, 55 % of a VO2max of 40 ml/kg/min).
    max_grade : float or None
        Steepest grade (absolute) the walker can use, e.g. 0.08 for a wheelchair; None for no limit.
    steps : bool
        Whether the walker can use stairs.
    min_speed : float
        Below this speed (m/s), a climb is infeasible.
    tolerance : float
        On an arc, steeper pieces shorter than this (m) in total are tolerated (kerb ramps, elevation noise).
    """
    name: str = "adult"
    speed: float = 1.35
    mass: float = 70.0
    cost_factor: float = 1.0
    power_reserve: float = 1.8
    max_grade: float | None = None
    steps: bool = True
    min_speed: float = 0.3
    tolerance: float = 10.0


@dataclass(frozen=True)
class Cyclist:
    """
    A cycling profile (rider and bicycle).

    mass : rider plus bicycle (kg); bike_mass : the bicycle alone (pushed when walking it).
    power, max_power : pedalling power on the flat and highest power on climbs (W).
    climb_factor : power rises by ``climb_factor * grade`` uphill (20: +100 % at +5 %), up to max_power.
    cda, crr, efficiency : drag area (m2), rolling resistance coefficient, drivetrain efficiency.
    descent_speed : braking speed downhill (km/h).
    walk_below : the rider walks the bicycle when riding would be slower than this (km/h).
    assist : motor power over rider power (0 for a bicycle, about 2 for a pedelec in "tour" mode).
    motor_power, assist_until : motor limit (W) and speed (km/h) where assistance is cut off;
    assistance fades out over the last 2 km/h.
    battery_efficiency : motor work over battery energy.
    """
    name: str = "casual"
    mass: float = 96.0
    bike_mass: float = 18.0
    power: float = 100.0
    max_power: float = 170.0
    climb_factor: float = 20.0
    cda: float = 0.55
    crr: float = 0.007
    efficiency: float = 0.93
    descent_speed: float = 25.0
    walk_below: float = 6.0
    assist: float = 0.0
    motor_power: float = 250.0
    assist_until: float = 25.0
    battery_efficiency: float = 0.8
    gross_efficiency: float = 0.20


@dataclass(frozen=True)
class Car:
    """
    A car.

    engine : "petrol", "diesel" or "electric".
    mass : with driver (kg); inertia : factor for rotating masses.
    cda, crr : drag area (m2) and rolling resistance coefficient.
    efficiency : wheel energy over fuel energy (combustion), or battery-to-wheel efficiency (electric).
    regen : share of braking energy returned to the battery (electric).
    idle_power : fuel power burnt at idle (W, combustion) or auxiliaries (W, electric), paid all along the trip.
    fuel_energy : lower heating value of the fuel (J/L).
    co2_per_litre : (tank-to-wheel, well-to-wheel) kg CO2e per litre, ADEME Base Carbone.
    grid_co2 : g CO2e per kWh at the plug (France 2024, direct emissions, RTE); charging : plug-to-battery
    efficiency.
    stop_delay : seconds of junction delay counted as one full stop (one red-light wait).
    """
    name: str = "petrol"
    engine: str = "petrol"
    mass: float = 1475.0
    inertia: float = 1.1
    cda: float = 0.65
    crr: float = 0.012
    efficiency: float = 0.20
    regen: float = 0.0
    idle_power: float = 6200.0
    fuel_energy: float = 32.0e6
    co2_per_litre: tuple = (2.20, 2.70)
    grid_co2: float = 21.7
    charging: float = 0.9
    stop_delay: float = 20.0


WALKERS = {
    "adult": Walker(),
    "older": Walker("older", speed=1.20, cost_factor=1.2, power_reserve=1.5),
    "frail": Walker("frail", speed=0.95, mass=65.0, cost_factor=1.25, power_reserve=1.3, max_grade=0.12),
    "child": Walker("child", speed=1.2, mass=30.0, cost_factor=1.3, power_reserve=1.6),
    "wheelchair": Walker("wheelchair", speed=0.9, mass=90.0, cost_factor=1.3, power_reserve=1.5, max_grade=0.08,
                         steps=False),
}

CYCLISTS = {
    "casual": Cyclist(),
    "commuter": Cyclist("commuter", mass=89.0, bike_mass=12.0, power=160.0, max_power=280.0, cda=0.42, crr=0.005,
                        efficiency=0.96, descent_speed=35.0, walk_below=5.0),
    "older": Cyclist("older", mass=92.0, power=70.0, max_power=120.0, descent_speed=22.0),
    "pedelec": Cyclist("pedelec", mass=103.0, bike_mass=25.0, power=80.0, max_power=120.0, crr=0.008,
                       efficiency=0.95, descent_speed=30.0, walk_below=0.0, assist=2.0),
    "speed_pedelec": Cyclist("speed_pedelec", mass=113.0, bike_mass=30.0, power=120.0, max_power=180.0, cda=0.50,
                             efficiency=0.95, descent_speed=45.0, walk_below=0.0, assist=4.0, motor_power=500.0,
                             assist_until=45.0),
    "cargo": Cyclist("cargo", mass=160.0, bike_mass=45.0, power=90.0, max_power=140.0, cda=0.75, crr=0.010,
                     descent_speed=25.0, walk_below=0.0, assist=2.0),
}

CARS = {
    "petrol": Car(),
    "diesel": Car("diesel", engine="diesel", mass=1550.0, efficiency=0.23, idle_power=5900.0, fuel_energy=35.9e6,
                  co2_per_litre=(2.49, 3.10)),
    "electric": Car("electric", engine="electric", mass=1775.0, efficiency=0.88, regen=0.65, idle_power=400.0),
}


def _profile(value, table: Mapping, kind: str):
    if isinstance(value, str):
        if value not in table:
            raise ValueError(f"unknown {kind} profile {value!r}; use one of {sorted(table)} or a {kind.title()}")
        return table[value]
    return value


# --------------------------------------------------------------------------------------------- walking

def lcda_power(speed, grade):
    """
    Gross metabolic power of walking (W/kg), LCDA equation (Looney et al. 2019).

    ``1.44 + 1.94 S^0.43 + 0.24 S^4 + 0.34 S G (1 - 1.05^(1 - 1.1^(G + 32)))`` with S in m/s and G the grade in
    percent. The graded term was checked only against a secondary reproduction of the paper.
    """
    s = np.asarray(speed, dtype=float)
    g = np.clip(np.asarray(grade, dtype=float), -0.45, 0.45) * 100.0
    return (STANDING_POWER + 1.94 * s ** 0.43 + 0.24 * s ** 4
            + 0.34 * s * g * (1.0 - 1.05 ** (1.0 - 1.1 ** (g + 32.0))))


def _wood_ratio(grade):
    """Walking speed on a grade over the level speed: paved-road model of Wood et al. (2023), angle in degrees."""
    theta = np.degrees(np.arctan(np.asarray(grade, dtype=float)))
    return np.exp(-0.00726 * theta - 0.00218 * theta ** 2)


def walking_speed(grade, walker: Walker | str = "adult") -> tuple[np.ndarray, np.ndarray]:
    """
    Speed (m/s) of a walker on a grade, and whether the grade is feasible.

    The behavioural speed ``walker.speed * W(grade)`` is kept unless the metabolic power it needs,
    ``cost_factor * lcda_power``, exceeds the ceiling ``power_reserve * cost_factor * lcda_power(speed, 0)``; then
    the walker slows down to the speed that meets the ceiling. Grades steeper than ``walker.max_grade`` or needing a speed under ``walker.min_speed`` are
    infeasible.
    """
    walker = _profile(walker, WALKERS, "walker")
    grade = np.asarray(grade, dtype=float)
    speed = walker.speed * _wood_ratio(grade)
    ceiling = walker.power_reserve * walker.cost_factor * float(lcda_power(walker.speed, 0.0))
    too_hard = walker.cost_factor * lcda_power(speed, grade) > ceiling
    if too_hard.any():
        lo, hi = np.zeros(int(too_hard.sum())), speed[too_hard]
        g = grade[too_hard]
        for _ in range(40):  # bisection: power increases with speed
            mid = (lo + hi) / 2
            over = walker.cost_factor * lcda_power(mid, g) > ceiling
            hi = np.where(over, mid, hi)
            lo = np.where(over, lo, mid)
        speed = speed.copy()
        speed[too_hard] = lo
    feasible = speed >= walker.min_speed
    if walker.max_grade is not None:
        feasible &= np.abs(grade) <= walker.max_grade + 1e-9
    return speed, feasible


def _walk_sections(lengths: np.ndarray, grades: np.ndarray, walker: Walker):
    speed, _ = walking_speed(grades, walker)
    speed = np.maximum(speed, 1e-3)
    used = lengths > 0
    time = np.where(used, lengths / speed, 0.0)
    power = walker.cost_factor * lcda_power(speed, grades) - STANDING_POWER
    energy = walker.mass * np.maximum(power, 0.0) * time
    # feasibility: a histogram bin is too steep only if its gentlest grade is; short pieces are tolerated
    check = grades
    if grades.shape[1] == len(BIN_GRADES) and np.allclose(grades[0], BIN_GRADES):
        check = np.broadcast_to(np.where(BIN_GRADES < 0, GRADE_BINS[1:], GRADE_BINS[:-1]), grades.shape)
    too_slow = speed < walker.min_speed
    too_steep = np.abs(check) > walker.max_grade + 1e-9 if walker.max_grade is not None else np.zeros_like(used)
    blocked = np.where(too_slow | too_steep, lengths, 0.0).sum(axis=1)
    return time.sum(axis=1), energy.sum(axis=1), blocked <= walker.tolerance


def _is_steps(edges: gpd.GeoDataFrame) -> np.ndarray:
    if "highway" not in edges.columns:
        return np.zeros(len(edges), bool)
    return edges["highway"].eq("steps").to_numpy()


def walk_energy(edges: gpd.GeoDataFrame, walker: Walker | str = "adult", suffix: str = "") -> gpd.GeoDataFrame:
    """
    Walking time and energy of every arc (direction u -> v).

    Adds ``time`` (s), ``speed`` (m/s, length over time), ``energy`` (J, net metabolic) and ``feasible``
    (False when more than ``walker.tolerance`` metres of the arc are steeper than ``walker.max_grade`` or need a
    speed under ``walker.min_speed``, or for stairs and a walker without ``steps``). With the grade histogram, a
    bin counts as too steep only when its gentlest grade is (e.g. the 10-15 % bin for a 8 % limit). *suffix* is appended to the
    column names, to keep several profiles side by side.

    Stairs (``highway=steps``) are climbed at half the level speed; their energy is the level cost plus
    ``m g climb / 0.24 + m g descent / 1.2``.
    """
    validate_edges(edges, require_projected=True)
    walker = _profile(walker, WALKERS, "walker")
    lengths, grades = grade_sections(edges)
    time, energy, feasible = _walk_sections(lengths, grades, walker)
    length = lengths.sum(axis=1)

    steps = _is_steps(edges)
    if steps.any():
        climb = np.nan_to_num(edges["climb"].to_numpy(dtype=float)) if "climb" in edges.columns else 0.0
        descent = np.nan_to_num(edges["descent"].to_numpy(dtype=float)) if "descent" in edges.columns else 0.0
        level_time = length / (walker.speed * 0.5)
        level_power = max(walker.cost_factor * float(lcda_power(walker.speed, 0.0)) - STANDING_POWER, 0.0)
        level_energy = walker.mass * level_power * length / walker.speed
        stair_energy = level_energy + walker.mass * GRAVITY * (climb / 0.24 + descent / 1.2)
        time = np.where(steps, level_time, time)
        energy = np.where(steps, stair_energy, energy)
        feasible = np.where(steps, walker.steps, feasible)

    out = edges.copy()
    out["time" + suffix] = time
    out["speed" + suffix] = np.divide(length, time, out=np.zeros_like(length), where=time > 0)
    out["energy" + suffix] = energy
    out["feasible" + suffix] = feasible
    return out


# --------------------------------------------------------------------------------------------- cycling

def _solve_speed(wheel_power, motor, a, b, hi=40.0):
    """Speed where ``wheel_power + motor(v)`` meets ``v (a v^2 + b)`` (bisection, unique positive root)."""
    lo = np.zeros_like(b)
    hi = np.full_like(b, hi)
    for _ in range(60):
        mid = (lo + hi) / 2
        surplus = wheel_power + motor(mid) - mid * (a * mid ** 2 + b)
        lo = np.where(surplus > 0, mid, lo)
        hi = np.where(surplus > 0, hi, mid)
    return (lo + hi) / 2


def _assist_fade(cyclist: Cyclist, v):
    cut = cyclist.assist_until / 3.6
    return np.clip((cut - v) / (2.0 / 3.6), 0.0, 1.0)


def cycling_speed(grade, cyclist: Cyclist | str = "casual") -> pd.DataFrame:
    """
    Riding speed on a grade, with the power split.

    Returns a frame with ``speed`` (m/s), ``rider_power`` and ``motor_power`` (W, at the pedals and motor), and
    ``walked`` (True when the rider pushes the bicycle at walking speed instead).
    """
    cyclist = _profile(cyclist, CYCLISTS, "cyclist")
    grade = np.atleast_1d(np.asarray(grade, dtype=float))
    theta = np.arctan(grade)
    a = 0.5 * AIR_DENSITY * cyclist.cda
    b = cyclist.mass * GRAVITY * (cyclist.crr * np.cos(theta) + np.sin(theta))
    eta = cyclist.efficiency

    def ride(rider, b):
        motor_max = np.minimum(cyclist.assist * rider, cyclist.motor_power)
        speed = _solve_speed(eta * rider, lambda v: eta * motor_max * _assist_fade(cyclist, v), a, b)
        return speed, motor_max

    rider = np.where(grade > 0, np.minimum(cyclist.power * (1 + cyclist.climb_factor * grade), cyclist.max_power),
                     cyclist.power)
    # downhill: no pedalling once the bicycle rolls faster than the rider's flat speed
    flat, _ = ride(np.array([cyclist.power]), np.array([cyclist.mass * GRAVITY * cyclist.crr]))
    coast = np.sqrt(np.maximum(-b, 0.0) / a)
    rider = np.where((b < 0) & (coast >= flat[0]), 0.0, rider)
    speed, motor_max = ride(rider, b)
    speed = np.minimum(speed, cyclist.descent_speed / 3.6)
    motor_power = motor_max * _assist_fade(cyclist, speed)
    walked = speed < cyclist.walk_below / 3.6
    walk = WALKERS["adult"]
    speed = np.where(walked, walk.speed * _wood_ratio(grade) * 0.8, speed)
    return pd.DataFrame({"speed": speed, "rider_power": np.where(walked, 0.0, rider),
                         "motor_power": np.where(walked, 0.0, motor_power), "walked": walked})


def bike_energy(edges: gpd.GeoDataFrame, cyclist: Cyclist | str = "casual", suffix: str = "") -> gpd.GeoDataFrame:
    """
    Cycling time and energy of every arc (direction u -> v).

    Adds ``time`` (s), ``speed`` (m/s), ``energy`` (J, metabolic: pedalling work over the gross efficiency, or
    the net walking cost where the bicycle is pushed), ``battery`` (J, e-bikes) and ``walked`` (metres pushed).
    Stairs are walked carrying the bicycle, at half walking speed.
    """
    validate_edges(edges, require_projected=True)
    cyclist = _profile(cyclist, CYCLISTS, "cyclist")
    lengths, grades = grade_sections(edges)
    # speeds only depend on the grade: solve once per distinct grade
    unique, inverse = np.unique(grades, return_inverse=True)
    ride = cycling_speed(unique, cyclist)
    pick = lambda column: ride[column].to_numpy()[inverse].reshape(grades.shape)  # noqa: E731
    speed, rider, motor, walked = pick("speed"), pick("rider_power"), pick("motor_power"), pick("walked")
    time = np.where(lengths > 0, lengths / np.maximum(speed, 1e-3), 0.0)
    pushed = replace(WALKERS["adult"], mass=cyclist.mass - cyclist.bike_mass)
    walk_power = np.maximum(lcda_power(speed, grades) - STANDING_POWER, 0.0) * pushed.mass
    metabolic = np.where(walked, walk_power, rider / cyclist.gross_efficiency) * time
    battery = motor / cyclist.battery_efficiency * time

    length = lengths.sum(axis=1)
    time_total, energy, battery_total = time.sum(axis=1), metabolic.sum(axis=1), battery.sum(axis=1)
    walked_m = (lengths * walked).sum(axis=1)
    steps = _is_steps(edges)
    if steps.any():
        carried = walk_energy(edges[steps], pushed)
        time_total[steps] = carried["time"].to_numpy() * 2.0
        energy[steps] = carried["energy"].to_numpy()
        battery_total[steps] = 0.0
        walked_m[steps] = length[steps]

    out = edges.copy()
    out["time" + suffix] = time_total
    out["speed" + suffix] = np.divide(length, time_total, out=np.zeros_like(length), where=time_total > 0)
    out["energy" + suffix] = energy
    out["battery" + suffix] = battery_total
    out["walked" + suffix] = walked_m
    return out


# --------------------------------------------------------------------------------------------- cars

def car_energy(edges: gpd.GeoDataFrame, car: Car | str = "petrol", nodes: gpd.GeoDataFrame | None = None,
               directed: bool = True, co2_scope: str = "wtw", suffix: str = "", **travel_options) -> gpd.GeoDataFrame:
    """
    Driving time, energy and CO2 of every arc (direction u -> v).

    Time comes from :func:`~policosm.geoNetworks.travel_time.car_travel_time` (unless the arcs already have its
    ``speed_kmh`` and ``delay`` columns; *nodes*, *directed* and *travel_options* are passed to it). For each grade
    section the wheels deliver ``F L`` with ``F = m g (crr cos a + sin a) + 0.5 rho CdA v^2`` at the running speed.
    Junction delays count as stops (``delay / car.stop_delay``), each losing ``0.5 inertia m v^2``.

    * combustion: ``fuel = (positive wheel energy + stops) / efficiency + idle_power * time``; downhill sections
      cost nothing but idling;
    * electric: ``battery = positive wheel energy / efficiency - regen * braking energy + stops * (1 / efficiency
      - regen) + auxiliaries * time``. A long descent can give a negative arc energy.

    Adds ``energy`` (J of fuel or battery), ``fuel`` (litres, combustion), ``co2`` (g: ``co2_scope`` "ttw" for
    exhaust only, "wtw" including fuel production; grid electricity for electric cars) and ``wheel_energy`` (J).
    """
    from policosm.geoNetworks.travel_time import car_travel_time

    validate_edges(edges, require_projected=True)
    car = _profile(car, CARS, "car")
    if car.engine not in ("petrol", "diesel", "electric"):
        raise ValueError("car.engine must be 'petrol', 'diesel' or 'electric'")
    if co2_scope not in ("ttw", "wtw"):
        raise ValueError("co2_scope must be 'ttw' or 'wtw'")
    if not {"speed_kmh", "delay"} <= set(edges.columns) or "time" not in edges.columns:
        edges = car_travel_time(edges, nodes, directed=directed, **travel_options)
    lengths, grades = grade_sections(edges)
    v = edges["speed_kmh"].to_numpy(dtype=float)[:, None] / 3.6
    theta = np.arctan(grades)
    force = car.mass * GRAVITY * (car.crr * np.cos(theta) + np.sin(theta)) + 0.5 * AIR_DENSITY * car.cda * v ** 2
    work = force * lengths
    traction, braking = np.clip(work, 0, None).sum(axis=1), np.clip(work, None, 0).sum(axis=1)
    stops = edges["delay"].to_numpy(dtype=float) / car.stop_delay
    kinetic = stops * 0.5 * car.inertia * car.mass * v[:, 0] ** 2
    time = edges["time"].to_numpy(dtype=float)

    out = edges.copy()
    if car.engine == "electric":
        energy = (traction / car.efficiency + car.regen * braking + kinetic * (1 / car.efficiency - car.regen)
                  + car.idle_power * time)
        out["energy" + suffix] = energy
        out["co2" + suffix] = energy / car.charging / 3.6e6 * car.grid_co2
    else:
        energy = (traction + kinetic) / car.efficiency + car.idle_power * time
        fuel = energy / car.fuel_energy
        out["energy" + suffix] = energy
        out["fuel" + suffix] = fuel
        out["co2" + suffix] = fuel * car.co2_per_litre[0 if co2_scope == "ttw" else 1] * 1000.0
    out["wheel_energy" + suffix] = traction + braking
    return out
