"""
Pick one typical recorded hand per sign for the pictures in the web app.
Run from the project folder after recording new data: python src/export_signs.py
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.data_loader import load_v2

FINGERS = [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12], [13, 14, 15, 16], [17, 18, 19, 20]]

def export(out_path='frontend/src/signs.json'):
    v1 = pd.read_csv('data/custom_landmarks.csv')
    v2 = load_v2('data/custom_landmarks_v2.csv').iloc[:, :64]  # without velocity
    v2.columns = v1.columns
    signs = {}
    for label, group in pd.concat([v1, v2]).groupby('label'):
        samples = group.iloc[:, 1:].values.astype(float)
        samples = samples[::max(1, len(samples) // 600)]
        typical = np.abs(samples - np.median(samples, axis=0)).sum(axis=1).argmin()
        hand = samples[typical].reshape(21, 3)

        # Same palm size for every sign, centred in a 100x100 box
        xy = hand[:, :2] * 36 / np.linalg.norm(hand[9] - hand[0])
        xy *= min(1, 82 / (xy.max(axis=0) - xy.min(axis=0)).max())
        xy += 50 - (xy.max(axis=0) + xy.min(axis=0)) / 2
        far_to_near = sorted(range(5), key=lambda f: -hand[FINGERS[f], 2].mean())
        signs[label] = {'p': [round(v, 1) for v in xy.ravel()], 'o': far_to_near}

    with open(out_path, 'w') as f:
        json.dump(signs, f, separators=(',', ':'))
    print(f"Wrote {len(signs)} signs to {out_path}")

if __name__ == '__main__':
    export()
