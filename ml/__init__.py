"""
Stage 3: machine learning on the lab's own data (design: docs/design/stage-3-machine-learning.md).

    dataset     ML's history: telemetry of every build, read once from the evidence, kept as snapshots named by
                their content hash (S3 ml/datasets/, or a local folder of evidence zips)
    baselines   reset points, incident labels and human review decisions (the CSV files next to this one)
    features    each build and test as numbers, and which earlier builds are comparable
    health      UC1: is this build normal? (robust statistics; Isolation Forest from 20 builds)
    forest      UC1 layers 2 and 3: Isolation Forest over all figures, with a conformal p-value
    changepoint UC2: when a series changed (Bayesian online change points) and the commits then
    rootcause   UC3: which component (personalised PageRank on the dependency graph)
    flaky       UC4: which tests fail by chance, and how sure are we?
    redundancy  UC5: tests that say the same thing (TF-IDF, containment, clusters)
    mutation    UC5 by behaviour and UC6: the kill matrix of a mutation run, set cover, test order (APFD)
    runtime     UC7: each test's time as a calibrated range, Pabot simulation, proposed timeouts
    triage      UC8: failures like earlier ones, new and surging log templates
    gaps        UC9: what no test reaches, and Robot <-> Xray traceability (exact checks, not ML)
    registry    model cards and lineage: every result traceable to its model, data and evidence
    insights    one build's results, as JSON and as lines for people
    share       those results as an HTML page, the Xray "ML insights" section and Grafana gauges
    review      the review list: what ML asks a person to decide (decisions go into reviews.csv)
    evaluate    every use case scored with its counts, and the results document (lab-ml-train)

Everything is advisory: nothing here changes a build's result. Run it with python -m ml.
"""
