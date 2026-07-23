#!/usr/bin/env bash
cd "$(dirname "$0")"
PYTHONPATH=src /opt/miniconda3/envs/nisar_tide/bin/python -m nisar_tide "$@"
