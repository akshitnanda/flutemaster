# FluteMaster Deep Stem-MIR & Score-to-Audio Validation Report

## Held-Out Ground-Truth Benchmark (3 Songs)

| Song | Verdict | GT BPM / Tala | Recovered BPM / Tala | Pickup | Onset Err | Drift/Bar | VibRPA / RawRPA / NegCtrl | NoteMed / Voiced% | Sam Err |
|---|---|---|---|---|---|---|---|---|---|
| `tujhe-dekha-to` | **PARTIAL** | 97 keherwa | 99 keherwa (2.1%) | 3.0b | 37.5 ms | 8.4 ms | 85.1% / 71.8% / 32.1% | 96.4% / 100.0% | 0.062b |
| `lag-ja-gale` | **PARTIAL** | 128 dadra | 130 dadra (1.6%) | 2.75b | 28.8 ms | 10.6 ms | 84.1% / 75.5% / 55.4% | 87.5% / 94.1% | 0.062b |
| `kesariya` | **PASS** | 94 keherwa | 94 keherwa (0.0%) | 5.125b | 22.5 ms | 121.5 ms | 86.7% / 86.0% / 36.9% | 100.0% / 100.0% | 0.0b |

## Validation Set (12 Archive Songs, 1956–2017)

| Song | Verdict | Prev BPM | Recovered BPM / Tala | Pickup | Concert Sa (cents) | Onset Err | VibRPA / RawRPA / NegCtrl | NoteMed / Voiced% | Sam Err | Note |
|---|---|---|---|---|---|---|---|---|---|---|
| `ajeeb-dastaan-hai-ye` | **FAIL** | 104 dadra | 98 dadra | 4.25b | 698.5 Hz (+0c) | 42.5 ms | 74.8% / 65.3% / 44.8% | 78.4% / 90.2% | 0.021b | notes [47, 88] |
| `o-re-majhi-mere-sajan-hai-us-par` | **PASS** | 66 keherwa | 68 keherwa | 6.0b | 694.4 Hz (-10c) | 41.3 ms | 87.2% / 84.7% / 39.0% | 92.3% / 100.0% | 0.062b | notes [54, 67] |
| `ye-sham-mastani` | **PARTIAL** | 102 keherwa | 115 keherwa | 3.375b | 363.6 Hz (-30c) | 23.3 ms | 88.3% / 77.1% / 52.0% | 82.3% / 97.1% | 0.042b | notes [0, 35] |
| `kahin-door-jab-din-dhal-jaye` | **PARTIAL** | 91 dadra | 90 keherwa | 2.375b | 508.4 Hz (-50c) | 39.0 ms | 82.6% / 74.6% / 38.9% | 88.4% / 100.0% | 0.021b | notes [0, 43] |
| `chura-liya-hai-tumne-jo` | **PARTIAL** | 80 keherwa | 78 keherwa | 3.0b | 294.4 Hz (+4c) | 50.0 ms | 94.1% / 88.7% / 37.4% | 100.0% / 100.0% | 0.021b | notes [0, 12] |
| `hothon-se-chhoo-lo-tum` | **PASS** | 99 dadra | 94 keherwa | 2.0b | 292.0 Hz (-10c) | 41.7 ms | 86.2% / 80.0% / 33.1% | 94.4% / 100.0% | 0.021b | notes [20, 56] |
| `koi-ye-kaise-bataaye` | **FAIL** | 64 keherwa | 83 dadra | 4.0b | 692.2 Hz (-16c) | 40.0 ms | 74.6% / 70.7% / 36.5% | 67.3% / 84.6% | 0.0b | notes [66, 131] |
| `ek-ladki-ko-dekha-to` | **PASS** | 92 keherwa | 81 keherwa | 5.125b | 470.4 Hz (+16c) | 28.3 ms | 86.0% / 82.1% / 32.4% | 100.0% / 100.0% | 0.083b | notes [0, 23] |
| `dil-diyan-gallan` | **PARTIAL** | 84 keherwa | 105 keherwa | 0.375b | 392.0 Hz (+0c) | 33.4 ms | 82.2% / 79.8% / 42.3% | 88.9% / 93.1% | 0.083b | notes [0, 29] |
| `ranjish-hi-sahi` | **FAIL** | 66 dadra | 72 dadra | 3.5b | 306.7 Hz (-25c) | 32.3 ms | 71.9% / 66.9% / 22.6% | 76.2% / 95.5% | 0.015b | notes [0, 22] |
| `tu-mile-dil-khile` | **FAIL** | 88 keherwa | 97 keherwa | 3.625b | 615.1 Hz (-20c) | 49.2 ms | 59.6% / 52.0% / 35.1% | 48.9% / 90.0% | 0.021b | notes [82, 132] |
| `kal-ho-na-ho-har-ghadi-badal-rahi-hai` | **PARTIAL** | 82 keherwa | 82 dadra | 0.25b | 261.6 Hz (+0c) | 29.2 ms | 86.0% / 77.1% / 35.1% | 95.5% / 100.0% | 0.028b | notes [37, 59] |
