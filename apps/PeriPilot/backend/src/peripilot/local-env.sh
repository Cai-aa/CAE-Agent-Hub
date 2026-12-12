#!/usr/bin/env bash
# Native Linux / WSL build using system MPI and shared libraries.
export OPENBLAS_NUM_THREADS=1
exec "$@"
