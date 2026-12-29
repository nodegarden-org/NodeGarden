"""Sensor recipe API — read-only product/hardware truth.

Static catalog data, not database state: recipes ship with the hub and change
only through a hub update, so there is no seeding step and no table to drift
away from the catalog. Board profiles go through SQLite for historical
reasons; a second copy of hardware truth in a database is exactly the failure
mode this catalog was created to end, so recipes are served straight from the
module that defines them.

The payload IS the catalog record. Nothing is reshaped on the way out, so a
frontend type written against this response cannot describe a field the
catalog does not have.
"""

from fastapi import APIRouter, HTTPException

from .catalog import SENSOR_RECIPES, recipes_for_measurement
from .measurements import MEASUREMENTS
from .model import standard_conflict

router = APIRouter(tags=["sensor-recipes"])


@router.get("/api/sensor-recipes")
def list_sensor_recipes():
    """The whole catalog.

    Ten small records. Returning them whole rather than as summaries costs a
    couple of kilobytes and saves the future Hardware Step a request per
    candidate at exactly the moment the user is waiting on a decision.
    """
    return {"items": SENSOR_RECIPES}


@router.get("/api/sensor-recipes/{recipe_id}")
def get_sensor_recipe(recipe_id: str):
    for entry in SENSOR_RECIPES:
        if entry["recipe_id"] == recipe_id:
            return entry
    raise HTTPException(404, detail=f"unknown recipe: {recipe_id}")


@router.get("/api/measurements")
def list_measurements():
    """The measurement vocabulary, each with the recipes that can deliver it.

    This is the mapping the future measurement step runs on: "the user wants
    EC — what hardware can do that, and which of it do we recommend?". It is a
    separate resource rather than a field on the recipe list because the
    question is asked in the other direction, and a frontend that inverted the
    list itself would be rebuilding the mapping the catalog already owns.
    """
    items = []
    for entry in MEASUREMENTS:
        options = [
            {
                "recipe_id": recipe["recipe_id"],
                "recipe_version": recipe["recipe_version"],
                "display_name": recipe["display_name"],
                "beginner_label": recipe["beginner_label"],
                "support_level": recipe["support_level"],
                "device_type": recipe["device_type"],
                "qualification": recipe["qualification"],
                "detection": recipe["detection"],
                "detection_reported": recipe["detection_reported"],
                # Which of this recipe's outputs answers THIS measurement —
                # a BME280 appears under three measurements and names a
                # different output each time.
                "output": next(
                    p["output"] for p in recipe["provides"]
                    if p["measurement"] == entry["measurement"]
                ),
                # A multi-output device brings its other measurements along
                # whether or not they were asked for. The UI needs to say so
                # lightly ("also reports air temperature and pressure"), and
                # cannot work that out from a per-measurement list.
                "also_provides": [
                    p["measurement"] for p in recipe["provides"]
                    if p["measurement"] != entry["measurement"]
                ],
            }
            for recipe in recipes_for_measurement(entry["measurement"])
        ]
        items.append({**entry, "recipes": options})
    return {"items": items}


@router.get("/api/sensor-recipes/{recipe_id}/conflicts")
def get_recipe_conflicts(recipe_id: str):
    """Which other recipes Standard Mode refuses to plan alongside this one.

    Derived from the structured compatibility constraints, in both directions:
    only the pH recipe declares the conductivity conflict, and asking an EC
    recipe must still find it.
    """
    subject = None
    for entry in SENSOR_RECIPES:
        if entry["recipe_id"] == recipe_id:
            subject = entry
            break
    if subject is None:
        raise HTTPException(404, detail=f"unknown recipe: {recipe_id}")

    conflicts = []
    for other in SENSOR_RECIPES:
        if other["recipe_id"] == recipe_id:
            continue
        found = standard_conflict(subject, other)
        if found:
            # ``with_recipe`` is the counterpart from the CALLER's side. The
            # constraint's own declared_by/applies_to stay as they are: only
            # pH declares the conductivity conflict, and flattening that away
            # would lose which recipe actually owns the rule.
            conflicts.append({"with_recipe": other["recipe_id"], **found})
    return {"recipe_id": recipe_id, "items": conflicts}
