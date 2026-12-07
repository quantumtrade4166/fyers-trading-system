#!/bin/bash
# NIFTY 1 DTE (pre closing-auction, to 2-Aug-2026): name | rules | params | entry | exit
cd /g/fyers_data_pipeline
R="-m backtesting.syn_tofro_1s.run_idx NIFTY 1"
P='"buffer":0,"strikes":3,"entry_gap":80,"exit_leg_below":0.5,"lots":10'
jobs_=(
 "syn_paper|syn|{\"lots\":10,\"buffer\":0,\"step\":50,\"exit_time\":\"15:28:00\",\"exit_leg_below\":0.5,\"entry_gap\":80,\"strike_gap\":50,\"strikes\":3,\"start_otm\":3}|09:20|15:28"
 "prem_paper|syn2|{\"lots\":4,\"buffer\":0,\"step\":100,\"exit_time\":\"15:29:00\",\"exit_leg_below\":0.5,\"entry_gap\":80,\"strike_gap\":100,\"strikes\":4,\"start_otm\":0}|09:20|15:29"
 "syn_live|syn|{\"lots\":1,\"buffer\":5,\"step\":50,\"exit_time\":\"15:29:00\",\"mtm_stop\":20000,\"profit_target\":15000,\"exit_leg_below\":0.5,\"entry_gap\":80,\"strike_gap\":50,\"strikes\":3,\"start_otm\":3}|09:20|15:29"
 "prem_live|syn2|{\"lots\":7,\"buffer\":0,\"step\":50,\"exit_time\":\"15:20:00\",\"mtm_stop\":10000,\"profit_target\":5500,\"profit_floor\":15000,\"exit_leg_below\":0.5,\"entry_gap\":80,\"strike_gap\":50,\"strikes\":3,\"start_otm\":2}|09:20|15:20"
)
for g in 100 50; do for n in 0 1 2; do
 jobs_+=("full_g${g}_otm$n|syn2|{$P,\"step\":$g,\"strike_gap\":$g,\"start_otm\":$n,\"exit_time\":\"15:15:00\"}|09:20|15:15")
 jobs_+=("e1445x1529_g${g}_otm$n|syn2|{$P,\"step\":$g,\"strike_gap\":$g,\"start_otm\":$n,\"exit_time\":\"15:29:00\"}|14:45|15:29")
 jobs_+=("m0915_g${g}_otm$n|syn2|{$P,\"step\":$g,\"strike_gap\":$g,\"start_otm\":$n,\"exit_time\":\"09:30:00\"}|09:15|09:30")
done; done
i=0
for j in "${jobs_[@]}"; do
  IFS='|' read -r name rules params entry exit_ <<< "$j"
  .venv/Scripts/python.exe $R "$rules" "$params" "$name" "$entry" "$exit_" 2026-01-01 2026-08-02 > backtesting/syn_tofro_1s/n1_$name.log 2>&1 &
  i=$((i+1)); if (( i % 6 == 0 )); then wait; fi
done
wait; echo ALL_RUNS_DONE
