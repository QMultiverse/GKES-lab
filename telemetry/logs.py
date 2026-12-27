"""
The services' logs of a run, reduced to templates (telemetry schema 2, optional build.log_templates; stage 3 UC8).

run.ps1 saves the gRPC server's and the consumer's logs of the run to results/<suite>/logs/ (they go into the
evidence zip, after its secret scan). Drain (He et al., 2017; the drain3 library) turns each line into a template,
numbers, ids and addresses masked: "Published employee_created for employee <NUM> to <*>". The telemetry keeps
each source's templates with their counts, the most frequent first, so ML can flag new and surging ones.
"""

import logging
import re
from pathlib import Path

FOLDER = "logs"
MOST = 50            # templates kept per source
LONGEST = 200        # characters kept per template
# masked before Drain sees the line: what changes from run to run but means nothing
MASKS = [
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?Z?\b"), "<TIME>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<UUID>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<IP>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.I), "<HEX>"),
    (re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])"), "<NUM>"),
]


def mask(line):
    for pattern, token in MASKS:
        line = pattern.sub(token, line)
    return line.strip()


def templates(lines):
    """{template: count} for the lines, most frequent first (at most MOST)."""
    from drain3 import TemplateMiner
    from drain3.template_miner_config import TemplateMinerConfig
    logging.getLogger("drain3").setLevel(logging.WARNING)
    config = TemplateMinerConfig()
    config.profiling_enabled = False
    miner = TemplateMiner(config=config)
    for line in lines:
        line = mask(line)
        if line:
            miner.add_log_message(line)
    found = {}
    for cluster in miner.drain.clusters:
        found[cluster.get_template()[:LONGEST]] = found.get(cluster.get_template()[:LONGEST], 0) + cluster.size
    return dict(sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))[:MOST])


def summarize(folder):
    """{source: {template: count}} for every *.log in folder (the source is the file's name), or None."""
    folder = Path(folder)
    files = sorted(folder.glob("*.log")) if folder.is_dir() else []
    if not files:
        return None
    return {f.stem: templates(f.read_text(encoding="utf-8", errors="replace").splitlines()) for f in files}


def problems(value):
    if value is None:
        return []
    if not isinstance(value, dict):
        return ["build.log_templates must be an object (source -> template -> count)"]
    found = []
    for source, counts in value.items():
        if not isinstance(counts, dict) or not all(isinstance(k, str) and isinstance(n, int) and n >= 0
                                                   for k, n in counts.items()):
            found.append(f"build.log_templates.{source} must map templates to counts")
    return found
