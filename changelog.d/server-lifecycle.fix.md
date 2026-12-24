**Restart in a container.** `POST /v1/admin/server/restart` ended the container instead of
restarting the AEOZ application. It now restarts in the same process if it is the main process of
the container. A stop of the container during the restart cancels it.
