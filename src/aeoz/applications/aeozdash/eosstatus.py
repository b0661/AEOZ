# AEOZ application status information

from typing import Optional

from aeoz.config.config import SettingsEOS
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.optimization.optimization import OptimizationSolution

# The latest information from the AEOZ application
eos_health: Optional[dict] = None
eos_solution: Optional[OptimizationSolution] = None
eos_plan: Optional[EnergyManagementPlan] = None
eos_config: Optional[SettingsEOS] = None
