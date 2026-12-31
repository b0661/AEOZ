**Prevent LMDB write contention from freezing the AEOZ application.** Opening a namespace and saving metadata now wait for a running write transaction before accessing LMDB's write lock.
