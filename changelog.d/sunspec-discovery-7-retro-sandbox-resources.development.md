The AI sandbox gets three quarters of the CPUs (at least 2) and half of the memory (at least 4 GiB)
of the docker engine instead of 4 CPUs and 10 GiB, with all launchers (`ai/run.sh`, `ai/run.ps1`,
`ai/run.bat`); `AI_SANDBOX_CPUS` and `AI_SANDBOX_MEMORY` set them by hand.
