"""
Build telemetry: each build's Robot results as structured data, written into the evidence zip as
<suite>/telemetry.json (listed in its manifest with a SHA-256), so later stages (observability, machine learning)
can reuse it.

    build.py      output.xml -> the telemetry document: tests, waits (the pipeline's delivery times) and build
    contract.py   the checks a document must pass before it is written
    read.py       telemetry from evidence zips, folders or S3, as pandas tables (older zips: from output.xml)
    __main__      the command line: build | summary

Design: docs/design/stage-1-build-telemetry.md
"""
