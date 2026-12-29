"""SensorRecipe — the canonical product/hardware authority.

    Measurement -> SensorRecipe -> BoardProfile -> (future) WiringPlanner

Start with model.py for the semantics, catalog.py for the Alpha data.
"""

from .catalog import (
    SENSOR_RECIPES,
    recipe_by_id,
    recipes_for_device_type,
    recipes_for_measurement,
    standard_recipes,
)
from .measurements import MEASUREMENTS, measurement_by_key

__all__ = [
    "MEASUREMENTS",
    "SENSOR_RECIPES",
    "measurement_by_key",
    "recipe_by_id",
    "recipes_for_device_type",
    "recipes_for_measurement",
    "standard_recipes",
]
