# FluteMaster Deep Stem-MIR & Score-to-Audio Validation Report

## Held-Out Ground-Truth Benchmark (3 Songs)

| Song | Verdict | GT BPM / Tala | Recovered BPM / Tala | Pickup | Onset Err | Drift/Bar | RPA ±50c (NoteMed / Voiced%) | Sam Err |
|---|---|---|---|---|---|---|---|---|
| `tujhe-dekha-to` | **FAIL** | 97 keherwa | 99 keherwa (2.1%) | 2.875b | 30.9 ms | 3.9 ms | 68.8% (87.5% / 97.0%) | 0.042b |
| `lag-ja-gale` | **PARTIAL** | 128 dadra | 127 dadra (0.8%) | 3.75b | 39.2 ms | 23.3 ms | 76.3% (73.9% / 92.0%) | 0.042b |
| `kesariya` | **PASS** | 94 keherwa | 94 keherwa (0.0%) | 5.125b | 22.5 ms | 121.5 ms | 85.6% (100.0% / 100.0%) | 0.0b |

## Validation Set (12 Archive Songs, 1956–2017)

| Song | Verdict | Prev BPM | Recovered BPM / Tala | Pickup | Concert Sa (cents) | Onset Err | RPA ±50c (NoteMed / Voiced%) | Sam Err | Note |
|---|---|---|---|---|---|---|---|---|---|
| `ajeeb-dastaan-hai-ye` | **FAIL** | 104 dadra | 99 dadra | 1.875b | 697.6 Hz (-2c) | 43.4 ms | 64.8% (89.2% / 94.9%) | 0.083b | notes [0, 39] |
| `o-re-majhi-mere-sajan-hai-us-par` | **PARTIAL** | 66 keherwa | 68 keherwa | 1.125b | 694.4 Hz (-10c) | 26.8 ms | 78.2% (85.3% / 100.0%) | 0.009b | notes [0, 75] |
| `ye-sham-mastani` | **PARTIAL** | 102 keherwa | 115 keherwa | 3.375b | 364.6 Hz (-25c) | 26.7 ms | 78.2% (85.3% / 97.1%) | 0.042b | notes [0, 35] |
| `kahin-door-jab-din-dhal-jaye` | **PARTIAL** | 91 dadra | 91 keherwa | 3.5b | 508.4 Hz (-50c) | 50.0 ms | 76.6% (88.9% / 97.8%) | 0.062b | notes [92, 138] |
| `chura-liya-hai-tumne-jo` | **PARTIAL** | 80 keherwa | 80 keherwa | 5.0b | 293.7 Hz (+0c) | 37.5 ms | 83.8% (100.0% / 94.4%) | 0.049b | notes [27, 45] |
| `hothon-se-chhoo-lo-tum` | **PARTIAL** | 99 dadra | 93 keherwa | 2.625b | 292.7 Hz (-6c) | 35.0 ms | 81.6% (92.0% / 100.0%) | 0.042b | notes [43, 68] |
| `koi-ye-kaise-bataaye` | **PARTIAL** | 64 keherwa | 120 dadra | 4.5b | 692.2 Hz (-16c) | 29.2 ms | 76.6% (71.0% / 100.0%) | 0.167b | notes [0, 31] |
| `ek-ladki-ko-dekha-to` | **PARTIAL** | 92 keherwa | 82 keherwa | 6.625b | 471.6 Hz (+20c) | 30.0 ms | 73.9% (82.3% / 100.0%) | 0.042b | notes [0, 34] |
| `dil-diyan-gallan` | **PARTIAL** | 84 keherwa | 105 keherwa | 0.375b | 393.0 Hz (+4c) | 33.3 ms | 80.7% (82.1% / 96.5%) | 0.083b | notes [0, 29] |
| `ranjish-hi-sahi` | **FAIL** | 66 dadra | 72 dadra | 3.5b | 305.4 Hz (-32c) | 35.1 ms | 68.1% (64.7% / 85.0%) | 0.015b | notes [0, 20] |
| `tu-mile-dil-khile` | **FAIL** | - - | - - | - | - | - | - | - | notes - |
| `kal-ho-na-ho-har-ghadi-badal-rahi-hai` | **FAIL** | 82 keherwa | 82 dadra | 4.0b | 261.6 Hz (+0c) | 41.2 ms | 68.0% (75.0% / 100.0%) | 0.146b | notes [95, 107] |
