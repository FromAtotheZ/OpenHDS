| Model | Internal name | OWON's file | Its size | Its SHA-256 | Status |
|---|---|---|---|---|---|
| HDS2202S | `HDS2202S_LS` | V2.5.1 | 1,201,321 | `b9e43a92cac33164d4affb9817406eafe28b4de599d1bfce6d4484150a42d0d7` | tested on real hardware |
| HDS2102 | `HDS2102_LS` | V4.7.1 | 1,201,321 | `a07b18622fc8124e4eedf32ed06ccbc32700c90bcdf187f76bd086bb83038050` | not tested: 100 MHz board, other FPGA design |
| HDS2102S | `HDS2102S_LS` | V4.7.1 | 1,201,321 | `59b6bdec7c13594e2379f3d50ee8e846eab6b250a1e5661d569dbb11adc62acb` | not tested: 100 MHz board, other FPGA design |
| HDS2202 | `HDS2202_LS` | V2.5.1 | 1,201,321 | `d7b03f6ee066cfcf8781be2c8fb8d5515493b98c553b6d9540d265bc6c0efcbd` | not tested: same FPGA design as the tested model |
| HDS242 | `HDS242_1` | V8.8.2 | 1,201,321 | `e8e7f6ac34f82f616fb1bfb3c1de341fa2d35711d4a341c0790ac800334f7850` | not tested: older board generation, other FPGA design |
| HDS242S | `HDS242S_1` | V8.8.2 | 1,201,321 | `b81db81bf72bae21139c72cb7cc8b3ebe517b6285e4ed5791ac15eb98b666807` | not tested: older board generation, other FPGA design |
| HDS272 | `HDS272_1` | V8.8.2 | 1,201,321 | `ade5db86e6a7e8ef61093101ddae6867dfcff60acf0e152e2a45097c97b42270` | not tested: older board generation, other FPGA design |
| HDS272S (V8 only) | `HDS272S_1` | HDS272 V8.8.2 | 1,201,321 | `ade5db86e6a7e8ef61093101ddae6867dfcff60acf0e152e2a45097c97b42270` | not tested: only for a scope that already shows V8.x; older board generation, other FPGA design |
| HDS307S | `HDS272SE_1` | V8.8.2 | 1,201,321 | `95be3c6096c8f95f2678f83d2fecf7501e3628bc38711cafebb125a3f8a4d689` | not tested: older board generation, other FPGA design |
| HDS310S | `HDS2102SE_LS` | V4.7.1 | 1,201,321 | `fff16f30f78830c0f54d8a3a232e38c0cc2d6fb9fa2c4794232d0a137945a7d8` | not tested: 100 MHz board, other FPGA design |
| HDS3202S | `HDS2202SE_LS` | V2.5.1 | 1,201,321 | `94b024edcbca22c6850a07b5b3ec988183d64d80c8cebd70c08e4d534b445d5e` | not tested: same FPGA design as the tested model |

The HDS272S (V8 only) is made from OWON's HDS272 file: OWON offers no HDS272S V8 file, and its files of every other version are the HDS272's with another name. Its page entry and patch files come in two: OpenHDS, and OWON's own firmware under the HDS272S name (no OpenHDS: the way back). Only for a scope that already shows V8.x: a scope on another version refuses both ("upgrade error 4") and stays as it is.
