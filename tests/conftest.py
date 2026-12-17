"""Runs before any test. Makes sure the tests work on the demo vault, whatever .env says.

A real vault named in .env must never be touched, copied or sent anywhere by a test run.
An empty setting that is already in the environment wins over the line in .env.
"""
import os

os.environ["STEWARD_VAULT"] = ""
os.environ["STEWARD_HIDDEN"] = "Private"
