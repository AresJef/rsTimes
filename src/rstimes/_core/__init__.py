"""Shared helpers for the Python adapters.

* ``opcodes`` names the shared native operation selectors.
* ``types`` checks Python value types and validates units and flags.
* ``optional`` loads pandas and Polars on demand and checks their versions.
* ``localization`` resolves local, named and fixed-offset time zones.
* ``formatting`` prepares format strings and locale data for native ``strptime`` parsing.
* ``protocol`` handles copy and pickle protocols, reconstruction and state restoration.
* ``polars_interop`` provides plain Series views and extracts null masks.
* ``pydt_calendar`` implements scalar calendar queries for Pydt.
"""
