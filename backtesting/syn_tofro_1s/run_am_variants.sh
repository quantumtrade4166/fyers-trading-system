#!/bin/bash
# owner 8-Dec: fix the morning book? 09:15:02 -> 14:44:30, stop / target variants (0 = off)
cd /g/fyers_data_pipeline
P='"buffer":0,"strikes":3,"entry_gap":80,"exit_leg_below":0.5,"lots":10,"exit_time":"14:44:30"'
i=0
for s in "g100_otm0|100|0" "g50_otm0|50|0" "g50_otm1|50|1"; do
  IFS='|' read -r nm g n <<< "$s"
  for v in "s0_t0|0|0" "s25_t50|25000|50000" "s25_t0|25000|0" "s0_t25|0|25000" "s0_t50|0|50000" "s50_t50|50000|50000" "s35_t50|35000|50000"; do
    IFS='|' read -r vn st tg <<< "$v"
    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m backtesting.syn_tofro_1s.run_idx NIFTY 1 syn2 "{$P,\"step\":$g,\"strike_gap\":$g,\"start_otm\":$n,\"mtm_stop\":$st,\"profit_target\":$tg}" amv_${vn}_$nm 09:15:02 14:44:30 2026-01-01 2026-12-31 > backtesting/syn_tofro_1s/n1_amv_${vn}_$nm.log 2>&1 &
    i=$((i+1)); if (( i % 7 == 0 )); then wait; fi
  done
done
wait; echo ALL_DONE
