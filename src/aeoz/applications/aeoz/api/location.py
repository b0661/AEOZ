"""Location endpoints provided by the AEOZ application."""

from fastapi import APIRouter

from aeoz.applications.aeoz.api.magneticdeclination import (
    router as magnetic_declination_router,
)
from aeoz.applications.aeoz.api.maptile import router as map_tile_router
from aeoz.applications.aeoz.api.roofdata import router as roof_data_router

router = APIRouter()
router.include_router(magnetic_declination_router)
router.include_router(map_tile_router)
router.include_router(roof_data_router)
