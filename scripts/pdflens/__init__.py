"""pdflens: grounded scientific-PDF reading for agents.

Public surface:
    pipeline.run(pdf, out_dir, opts)  -> document model (dicts, JSON-ready)
    query.search / query.verify       -> evidence lookup
    quality.build_report              -> self-check report
    contract.build_result             -> result.json shaped by the case contract
"""

__version__ = "1.0.0"
