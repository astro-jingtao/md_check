"""Providers backed by an external tool: one module per npm package md-check drives through a Node shim.

A module here hands documents to its tool and maps what comes back onto
findings. The tool's packages are ensured before any provider runs
(:mod:`md_check.cli`); a tool that cannot be made available stops the run
with exit code 2 — no provider here falls back to a built-in check.
"""
