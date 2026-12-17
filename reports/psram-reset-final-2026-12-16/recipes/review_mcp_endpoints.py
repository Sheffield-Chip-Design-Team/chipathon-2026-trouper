#!/usr/bin/env python3
"""Review anonymous MCP endpoint renumbering against the prior final netlist.
Usage: script old.nl.v old_baseline.json new.evidence new.nl.v
Prints a review record; exits nonzero if logical Q nets or through nets differ.
Run audit_mcp.py separately for resolved max/min paths and contract checks.
"""
import hashlib
import json
from pathlib import Path
import re
import sys

old_nl, baseline_path, evidence_path, new_nl = map(Path, sys.argv[1:])
evidence = evidence_path.read_text().splitlines()
stage = next(x.split('|')[2] for x in evidence if x.startswith('MCP_AUDIT|stage|'))
prior = json.loads(baseline_path.read_text())['stages'][stage]
current = {}
for line in evidence:
    f = line.split('|')
    if f[0] == 'MCP_GROUP':
        current[f[1]] = dict(setup=int(f[2]), hold=int(f[3]), through=[], endpoint=[])
    elif f[0] == 'MCP_OBJECT':
        current[f[1]][f[2]].append(f[3])

def qmap(path):
    result = {}
    for m in re.finditer(r'^\s*(\S+)\s+(\S+)\s*\((.*?)\);', path.read_text(), re.M | re.S):
        pins = dict(re.findall(r'\.(\w+)\s*\(\s*(.*?)\s*\)', m[3], re.S))
        if 'Q' in pins:
            result[m[2]] = pins['Q']
    return result

old_q, new_q = qmap(old_nl), qmap(new_nl)
assert set(prior) == set(current), 'MCP group set differs'
review = {}
for name, old in prior.items():
    new = current[name]
    assert (old['setup'], old['hold']) == (new['setup'], new['hold']), name
    assert sorted(old['through']) == sorted(new['through']), (name, 'through set differs')
    a = sorted(old_q[cell] for cell in old['endpoint'])
    b = sorted(new_q[cell] for cell in new['endpoint'])
    assert a == b, (name, 'logical Q endpoint set differs', sorted(set(a)-set(b)), sorted(set(b)-set(a)))
    review[name] = dict(setup=new['setup'], hold=new['hold'], through_count=len(new['through']),
                        endpoint_count=len(b), endpoint_q_nets=b,
                        anonymous_endpoint_names_changed=old['endpoint'] != new['endpoint'])
print(json.dumps(dict(stage=stage, verdict='PASS', groups=review,
                     inputs={str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in [old_nl, baseline_path, evidence_path, new_nl]}), indent=2))
