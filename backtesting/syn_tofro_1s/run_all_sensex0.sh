#!/bin/bash
# every SENSEX 0 DTE setup tested so far: name | rules | params | entry | exit
cd /g/fyers_data_pipeline
R="-m backtesting.syn_tofro_1s.run_sensex0"
P='"buffer":0,"strikes":3,"entry_gap":100,"exit_leg_below":0.5,"lots":10'
L='{"lots":7,"buffer":0,"step":200,"strike_gap":200,"strikes":3,"start_otm":1,"exit_time":"15:20:00","mtm_stop":25000,"profit_target":25000,"lock_start":20000,"keep_pct":50,"entry_gap":100,"exit_leg_below":0.5}'
jobs_=(
 "syn_paper|syn|{\"lots\":10,\"buffer\":5,\"step\":100,\"strike_gap\":100,\"strikes\":3,\"start_otm\":0,\"exit_time\":\"15:29:00\",\"entry_gap\":100,\"exit_leg_below\":0.5}|09:20|15:15"
 "prem_paper_otm0|syn2|{$P,\"step\":200,\"strike_gap\":200,\"start_otm\":0,\"exit_time\":\"15:15:00\"}|09:20|15:15"
 "prem_paper_otm1|syn2|{$P,\"step\":200,\"strike_gap\":200,\"start_otm\":1,\"exit_time\":\"15:15:00\"}|09:20|15:15"
 "prem_paper_otm2|syn2|{$P,\"step\":200,\"strike_gap\":200,\"start_otm\":2,\"exit_time\":\"15:15:00\"}|09:20|15:15"
 "prem_live|syn2|$L|09:20|15:15"
 "prem_live_1445|syn2|$L|14:45|15:15"
)
for g in 200 100; do for n in 0 1 2; do
 jobs_+=("prem1445x1529_g${g}_otm$n|syn2|{$P,\"step\":$g,\"strike_gap\":$g,\"start_otm\":$n,\"exit_time\":\"15:29:00\"}|14:45|15:29")
 jobs_+=("m0915_g${g}_otm$n|syn2|{$P,\"step\":$g,\"strike_gap\":$g,\"start_otm\":$n,\"exit_time\":\"09:30:00\"}|09:15|09:30")
done; done
i=0
for j in "${jobs_[@]}"; do
  IFS='|' read -r name rules params entry exit_ <<< "$j"
  .venv/Scripts/python.exe $R "$rules" "$params" "$name" "$entry" "$exit_" > backtesting/syn_tofro_1s/$name.log 2>&1 &
  i=$((i+1)); if (( i % 6 == 0 )); then wait; fi
done
wait; echo ALL_RUNS_DONE
