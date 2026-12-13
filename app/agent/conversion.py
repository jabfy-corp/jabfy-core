"""Deterministic conversion of human units to device units: the model never does the arithmetic."""
import math
from decimal import ROUND_HALF_UP, Decimal

PARAM_POURCENTAGE = "brightness_pct"
PARAM_APPAREIL = "brightness"


def pourcentage_vers_echelle(pourcentage: int | float, maximum: int) -> int:
    """Map 0-100 % onto 0..maximum, half rounded up. Anything outside 0-100 is refused."""
    if isinstance(pourcentage, bool) or not isinstance(pourcentage, (int, float)) \
            or not 0 <= pourcentage <= 100:
        raise ValueError(f"Pourcentage invalide : {pourcentage!r}, attendu un nombre entre 0 et 100.")
    return int((Decimal(str(pourcentage)) * maximum / 100).to_integral_value(ROUND_HALF_UP))


def convertir_luminosite(params: dict, maximum: int) -> dict:
    """Replace brightness_pct by the device's brightness; params without it pass through untouched."""
    if PARAM_POURCENTAGE not in params:
        return params
    reste = {k: v for k, v in params.items() if k != PARAM_POURCENTAGE}
    return {**reste, PARAM_APPAREIL: pourcentage_vers_echelle(params[PARAM_POURCENTAGE], maximum)}
