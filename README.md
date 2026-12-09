# Digital Collapse Clock

An open, verifiable global systemic cyber-risk clock built exclusively from public technical telemetry.

## What It Measures

Instead of counting noisy breach headlines, the **Digital Collapse Clock** tracks the physical race between **accelerating exploitation pressure** $A(t)$ and **global defense & recovery capacity** $C(t)$:

1. **Patch Window Collapse (45%):** monthly volume of actively exploited vulnerabilities in [CISA KEV](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) cross-referenced against official CVE publication dates ([CVEProject `cvelistV5`](https://github.com/CVEProject/cvelistV5)) where Time-to-Exploit is $\le 14$ days (faster than standard enterprise emergency patching).
2. **Monoculture Hub Pressure (25%):** actively exploited vulnerabilities targeting shared global single points of failure (cloud control planes, VPN/edge gateways, major operating systems, core networking).
3. **Physical Internet Outages (20%) & Recovery Speed MTTR (10%):** macroscopic country-level BGP and Active Probing outage telemetry from [Georgia Tech IODA v2](https://ioda.inetintel.cc.gatech.edu/).

Commercial small-business ransomware feeds are explicitly excluded from the primary systemic index to avoid confounding criminal noise with civilizational infrastructure risk.

## Secondary Scientific Models

Available under the expandable research panel and in `app/models/`:
- **Sectoral Recovery Queues:** $B_{s,t+1} = \max(0, B_{s,t} + A_{s,t} - C_s)$ and $\rho_{s,t} = \mathbb{E}[A_{s,t}] / C_s$ across 10 critical infrastructure sectors.
- **Cascade Spectral Radius:** $R_{\text{cascade}} = \rho(K)$ via NetworkX dependency graph and Perron–Frobenius eigenvector attribution.
- **Self-Exciting Waves:** exponential Hawkes process MLE ($\lambda(t) = \mu + \sum \alpha e^{-(t-t_i)/\tau}$) tested via likelihood-ratio test against homogeneous Poisson null.
- **Bayesian Forecast & Walk-Forward Backtest:** rolling out-of-sample evaluation (strictly no lookahead) benchmarked by Brier Skill Score against a seasonal baseline.

## Open for Critique

This project is published as an open, falsifiable hypothesis — not a prophecy.
- Download the complete raw JSON snapshot directly from the web interface.
- Open a Discussion or Issue to challenge weights, defense adaptation rates, SPOF proxies, or propose 2027 falsification criteria.

## Static Build & Autonomous Daily Updates

Zero server, zero database hosting, zero cookies, zero external trackers:

```bash
pip install -r requirements.txt
PYTHONPATH=. python build_static.py --ingest
```

The included `.github/workflows/daily-publish.yml` automatically fetches fresh public telemetry at `06:15 UTC` daily and deploys `dist/` to GitHub Pages.

## License

MIT / CC0 public research data aggregation.
