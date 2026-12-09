"""Render the saved paired Risk #84 sweep; no new simulations.

python3 -m sim.sims.plot_risk84_degradation reports/risk84-degradation/main
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    rows = json.loads((args.directory / "results.json").read_text())
    fig, axes = plt.subplots(2, 2, figsize=(10, 7), sharex=True, sharey=True)
    for rr, sf in enumerate([7, 12]):
        for cc, bw in enumerate([250, 125]):
            ax = axes[rr, cc]
            for onset, style in [(-4.75, "-"), (0, "--")]:
                selected = sorted((r for r in rows if r["sf"] == sf and r["bw_khz"] == bw
                                   and r["onset_symbols"] == onset), key=lambda r:r["snr_db"])
                for key, color, name in [("clean_detect", "#20639b", "Clean"),
                                         ("fault_detect", "#cf4b27", "Capture gap")]:
                    snr = [r["snr_db"] for r in selected]
                    probability = np.array([r[key]/r["trials"] for r in selected])
                    trials = np.array([r["trials"] for r in selected])
                    z = 1.96
                    center = (probability+z*z/(2*trials))/(1+z*z/trials)
                    spread = z*np.sqrt(probability*(1-probability)/trials+z*z/(4*trials**2))/(1+z*z/trials)
                    label = name + (", 3.25 preamble symbols left" if onset < 0 else ", packet starts at re-arm")
                    ax.plot(snr, probability*100, style, color=color, linewidth=1.8,
                            marker="o" if onset < 0 else None, markersize=3, label=label)
                    if onset < 0:
                        ax.fill_between(snr, (center-spread)*100, (center+spread)*100, color=color, alpha=.12)
            ax.set_title(f"SF{sf}, BW {bw} kHz")
            ax.grid(alpha=.25)
            ax.set_ylim(-2, 102)
            if rr == 1:
                ax.set_xlabel("Selected-antenna SNR at 500 kS/s (dB)")
            if cc == 0:
                ax.set_ylabel("SC lock before preamble ends (%)")
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=2, fontsize=9, bbox_to_anchor=(.5, .005))
    fig.suptitle("Risk #84: first decision matters when a preamble is already underway")
    fig.tight_layout(rect=(0, .10, 1, .95))
    fig.savefig(args.directory / "detection.png", dpi=180)
    fig.savefig(args.directory / "detection.pdf")


if __name__ == "__main__":
    main()
