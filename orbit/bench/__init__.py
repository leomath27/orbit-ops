"""Flatsat bench bridge: real sensor channels from NI hardware into orbit-ops telemetry.

A flatsat is a satellite's avionics laid out on a bench. This package reads its channels
(battery voltage, panel temperature, bus current) through NI-DAQmx or a running NI FlexLogger
project, timestamps them in UTC and posts them to `POST /telemetry` in batches, so the same
ingest, limit checking and alerting used for on-orbit telemetry runs against bench hardware.
"""
