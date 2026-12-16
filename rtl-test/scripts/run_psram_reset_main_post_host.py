#!/usr/bin/env python3
"""Stage and submit post-P&R checks for the current-main reset candidate.
Run on the host with hq* configured; never promotes final/ automatically.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

PNR_JOB = 10563
DESIGN = Path('/srv/eda/designs/timothyn-dev/lora-mimo/pd/pnr_post_10563')
PNR = Path('/srv/eda/runs/timothyn-dev/lora-mimo/10563')
BASE = Path('/srv/eda/runs/timothyn-dev/lora-mimo/10539/pnr_psram_reset_main')
REPORT = Path(__file__).resolve().parents[2] / 'reports/psram-reset-final-2026-12-16'
TERMINAL = {'DONE', 'FAILED', 'CANCELLED'}


def status(job):
    raw = subprocess.check_output(['hqstat', '--json', '--limit', '1000'],
                                  text=True, stderr=subprocess.DEVNULL)
    rows = [r for r in json.loads(raw) if r['id'] == job]
    if not rows:
        raise RuntimeError(f'Job {job} absent from scheduler page; inspect before retrying')
    return rows[0]


def wait(job):
    while True:
        r = status(job)
        print(f"job {job}: {r['state']} {r.get('elapsed', '')}", flush=True)
        if r['state'] in TERMINAL:
            if r.get('exit_code') != 0 or r['state'] != 'DONE':
                raise RuntimeError(f'Job failed: {job}, {r}')
            return r
        time.sleep(50)


def submit(label, script, cpus, mem, node='proxmox-agent'):
    text = subprocess.check_output([
        'hqsub', '--project', 'lora-mimo', '--name', f'post10563-{label}',
        '--image', 'chipathon26', '--cpus', str(cpus), '--mem', mem,
        '--node', node, str(DESIGN / script)], text=True)
    print(text.strip(), flush=True)
    return int(re.search(r'Submitted job\s+(\d+)', text).group(1))


def cp(src, dst):
    dst = DESIGN / dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def main():
    REPORT.mkdir(parents=True, exist_ok=True)
    wait(PNR_JOB)
    run = PNR / 'eco_run'
    state = sorted(run.glob('*-stapostpnr/state_out.json'))[-1]
    metrics = json.loads(state.read_text())['metrics']
    for key in ['timing__setup__ws__corner:nom_tt_025C_3v30', 'timing__hold__ws__corner:nom_tt_025C_3v30']:
        assert metrics[key] >= 0, (key, metrics[key])
    for key in ['design__max_slew_violation__count__corner:nom_tt_025C_3v30', 'design__max_cap_violation__count__corner:nom_tt_025C_3v30']:
        assert metrics[key] == 0, (key, metrics[key])
    f = run / 'final'
    for src, dst in [
        (f / 'gds/trouper_top.gds', 'streamout.gds'),
        (f / 'nl/trouper_top.nl.v', 'route.nl.v'),
        (BASE / 'run/06-yosys-synthesis/trouper_top.nl.v', 'synth.nl.v'),
        (BASE / 'src/config/pnr_32m_scoped_v25_b6_signoff.sdc', 'signoff.sdc'),
        (f / 'spef/nom/trouper_top.nom.spef', 'trouper_top.nom.spef'),
        (f / 'sdf/nom_tt_025C_3v30/trouper_top__nom_tt_025C_3v30.sdf', 'typical.sdf'),
        (f / 'pnl/trouper_top.pnl.v', 'trouper_top.pnl.v'),
        (f / 'odb/trouper_top.odb', 'minff/trouper_top.odb'),
        (f / 'nl/trouper_top.nl.v', 'minff/trouper_top.nl.v'),
        (BASE / 'src/config/pnr_32m_scoped_v25_b6_signoff.sdc', 'minff/trouper_top.sdc'),
        (f / 'spef/min/trouper_top.min.spef', 'minff/spef/min/trouper_top.min.spef'),
    ]:
        cp(src, dst)
    jobs = {'pnr': PNR_JOB}
    jobs['bridges'] = submit('bridges', 'run_bridges.sh', 2, '8G')
    jobs['mcp'] = submit('mcp', 'run_mcp.sh', 2, '8G')
    (REPORT / 'post_jobs.json').write_text(json.dumps(jobs, indent=2) + '\n')
    wait(jobs['bridges'])
    bridge = Path(f"/srv/eda/runs/timothyn-dev/lora-mimo/{jobs['bridges']}/trouper_top.gds")
    cp(bridge, 'trouper_top.gds')
    manifest = {}
    for name in ['streamout.gds', 'trouper_top.gds', 'route.nl.v', 'synth.nl.v',
                 'signoff.sdc', 'typical.sdf', 'trouper_top.pnl.v',
                 'trouper_top.nom.spef', 'reference_tile.gds']:
        p = DESIGN / name
        manifest[name] = {'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                          'bytes': p.stat().st_size}
    (REPORT / 'post_input_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    jobs['drc'] = submit('full-drc', 'run_drc.sh', 9, '24G')
    jobs['validation'] = submit('gls-lvs-seam', 'run_validation.sh', 4, '16G')
    jobs['minff'] = submit('minff-diagnostic', 'run_minff.sh', 2, '8G', 'gaming-pc')
    (REPORT / 'post_jobs.json').write_text(json.dumps(jobs, indent=2) + '\n')
    pending = {k: j for k, j in jobs.items() if k not in {'pnr', 'bridges'}}
    results = {}
    while pending:
        for name, job in list(pending.items()):
            r = status(job)
            print(f"{name}: job {job} {r['state']} {r.get('elapsed', '')}", flush=True)
            if r['state'] in TERMINAL:
                results[name] = {k: r.get(k) for k in ['id', 'state', 'exit_code', 'elapsed', 'error_msg']}
                del pending[name]
                (REPORT / 'post_job_results.json').write_text(json.dumps(results, indent=2) + '\n')
        if pending:
            time.sleep(50)
    if any(r['state'] != 'DONE' or r['exit_code'] != 0 for r in results.values()):
        raise RuntimeError(f'Post-P&R job failure: {results}')
    print('All post-P&R jobs completed; review evidence and MCP baseline before promotion.', flush=True)


if __name__ == '__main__':
    main()
