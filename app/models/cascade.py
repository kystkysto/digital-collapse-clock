"""Model 2: Inter-sector Cascade Dependency Graph and Spectral Radius R_cascade = ρ(K)."""
from __future__ import annotations

from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

from app.config import SECTOR_BY_ID, SECTOR_IDS

# Structural prior matrix K_prior[target_i, source_j]:
# Expected downstream significant failures in sector i caused by 1 major failure in sector j.
# Transparent, documented structural baseline calibrated so baseline ρ(K_prior) ≈ 0.62 < 1.
PRIOR_EDGES: list[tuple[str, str, float, str]] = [
    ("energy_utilities", "cdn_dns_network", 0.34, "Power to IXPs, telecom exchanges and base stations"),
    ("energy_utilities", "cloud_infra", 0.24, "Data center power beyond backup diesel autonomy"),
    ("energy_utilities", "healthcare", 0.28, "Hospital subsystems and cold chain"),
    ("energy_utilities", "transport_logistics", 0.26, "Rail, ports, traffic signaling and fuel pumps"),
    ("energy_utilities", "manufacturing_industrial", 0.32, "Continuous plants and OT/ICS"),
    ("cdn_dns_network", "cloud_infra", 0.30, "BGP/DNS routing and cloud control plane reachability"),
    ("cdn_dns_network", "finance", 0.28, "Payment gateways, clearing networks and POS"),
    ("cdn_dns_network", "comms_media_ai", 0.34, "Reachability of messaging, AI APIs and media"),
    ("cdn_dns_network", "government", 0.20, "Digital registries, customs and interagency links"),
    ("cdn_dns_network", "transport_logistics", 0.18, "Fleet telemetry and dispatch routing"),
    ("cloud_infra", "finance", 0.26, "Cloud banking, transaction processing and antifraud"),
    ("cloud_infra", "comms_media_ai", 0.38, "LLM hosting, SaaS and communication backbones"),
    ("cloud_infra", "software_supply_chain", 0.24, "CI/CD runners, artifact storage and package registries"),
    ("cloud_infra", "transport_logistics", 0.22, "Warehouse, aviation and maritime scheduling"),
    ("cloud_infra", "healthcare", 0.16, "Cloud EHR and clinical coordination"),
    ("cloud_infra", "government", 0.14, "Hosted public portals and digital identity"),
    ("software_supply_chain", "cloud_infra", 0.24, "Shared libraries, hypervisors and edge KEVs"),
    ("software_supply_chain", "cdn_dns_network", 0.20, "Network OS and perimeter gateway vulnerabilities"),
    ("software_supply_chain", "finance", 0.22, "Enterprise software, ERP and crypto libraries"),
    ("software_supply_chain", "healthcare", 0.18, "Shared clinical software vendors"),
    ("software_supply_chain", "manufacturing_industrial", 0.20, "SCADA/ICS and industrial software vendors"),
    ("software_supply_chain", "government", 0.18, "Widespread enterprise platform flaws"),
    ("finance", "transport_logistics", 0.16, "Fuel, freight and customs settlement"),
    ("finance", "energy_utilities", 0.10, "Energy market clearing and billing"),
    ("finance", "manufacturing_industrial", 0.14, "Working capital and supplier payments"),
    ("transport_logistics", "energy_utilities", 0.16, "Fuel and spare parts delivery"),
    ("transport_logistics", "healthcare", 0.14, "Pharmaceutical and consumables supply"),
    ("transport_logistics", "manufacturing_industrial", 0.22, "Just-in-time raw materials and components"),
    ("comms_media_ai", "software_supply_chain", 0.10, "Incident response coordination and DevOps comms"),
    ("comms_media_ai", "finance", 0.08, "Customer authentication and alerts"),
    ("government", "finance", 0.10, "Regulatory registries, KYC and tax clearance"),
    ("government", "transport_logistics", 0.12, "Customs clearance and transit permits"),
]


def _build_prior_matrix() -> np.ndarray:
    idx = {sid: i for i, sid in enumerate(SECTOR_IDS)}
    k = np.zeros((len(SECTOR_IDS), len(SECTOR_IDS)), dtype=float)
    for src, dst, w, _ in PRIOR_EDGES:
        k[idx[dst], idx[src]] = w
    return k


def _spectral_radius(mat: np.ndarray) -> tuple[float, np.ndarray]:
    eigvals, eigvecs = np.linalg.eig(mat)
    abs_vals = np.abs(eigvals)
    dom_idx = int(np.argmax(abs_vals))
    radius = float(abs_vals[dom_idx])
    dom_vec = np.abs(np.real(eigvecs[:, dom_idx]))
    if dom_vec.sum() > 0:
        dom_vec = dom_vec / dom_vec.sum()
    return radius, dom_vec


def compute_cascade_model(
    daily_sector_counts: pd.DataFrame,
    sector_rhos: dict[str, float],
    active_kev_pressure: float = 0.0,
) -> dict[str, Any]:
    """Compute effective cascade matrix K, R_cascade = ρ(K), and structural vs empirical attribution.

    K_effective[i, j] = env_multiplier * ((1 - beta) * K_prior + beta * K_emp) * strain_factor(i)
    where strain_factor(i) increases transmission into sectors already operating near/above ρ_i >= 0.85.
    """
    k_prior = _build_prior_matrix()
    prior_radius, _ = _spectral_radius(k_prior)
    n = len(SECTOR_IDS)

    # Empirical cross-sector co-occurrence in 3-day windows over last 180 days
    k_emp = np.zeros((n, n), dtype=float)
    empirical_pairs_observed = 0
    if not daily_sector_counts.empty:
        recent = daily_sector_counts.reindex(columns=SECTOR_IDS, fill_value=0.0).tail(180)
        # Binary indicator of elevated sector activity (above sector 75th percentile or >= 1 for infra)
        roll3 = recent.rolling(3, min_periods=1).sum()
        active = pd.DataFrame(index=roll3.index)
        for sid in SECTOR_IDS:
            s = roll3[sid]
            thresh = max(1.0, float(np.percentile(s, 75))) if (s > 0).any() else 1.0
            active[sid] = (s >= thresh).astype(float)
        mat_a = active.to_numpy(dtype=float)  # (T, n)
        col_sums = mat_a.sum(axis=0)
        co = mat_a.T @ mat_a  # (n, n)
        for i in range(n):
            for j in range(n):
                if i == j or k_prior[i, j] <= 0:
                    continue
                if col_sums[j] >= 3:
                    # Conditional probability P(sector i stressed | sector j stressed in 3d window)
                    cond_p = float(co[i, j] / col_sums[j])
                    k_emp[i, j] = min(0.65, cond_p * 0.55)
                    if co[i, j] > 0:
                        empirical_pairs_observed += 1

    # Blend structural prior (75%) with empirical co-occurrence (25% when enough data exists)
    beta = 0.25 if empirical_pairs_observed >= 6 else 0.0
    k_base = (1.0 - beta) * k_prior + beta * k_emp

    # Environmental amplifier: active KEV vulnerability pressure + overloaded target sectors
    kev_mult = 1.0 + min(0.28, max(0.0, active_kev_pressure) * 0.14)
    k_eff = k_base.copy() * kev_mult
    for i, sid in enumerate(SECTOR_IDS):
        rho_i = float(sector_rhos.get(sid, 0.5))
        # When a target sector is already strained (ρ > 0.8), it absorbs incoming shocks worse
        strain_amp = 1.0 + max(0.0, rho_i - 0.75) * 0.45
        k_eff[i, :] *= min(1.45, strain_amp)

    r_cascade, dom_vec = _spectral_radius(k_eff)

    # Also compute right-eigenvector of K^T (upstream source amplification importance)
    _, src_vec = _spectral_radius(k_eff.T)

    # Build NetworkX directed graph for centrality and UI visualization
    g = nx.DiGraph()
    for i, sid in enumerate(SECTOR_IDS):
        g.add_node(sid, label=SECTOR_BY_ID[sid]["label"], short=SECTOR_BY_ID[sid]["short"])

    edges_payload: list[dict[str, Any]] = []
    idx = {sid: i for i, sid in enumerate(SECTOR_IDS)}
    for src, dst, prior_w, mech in PRIOR_EDGES:
        eff_w = float(k_eff[idx[dst], idx[src]])
        emp_w = float(k_emp[idx[dst], idx[src]])
        g.add_edge(src, dst, weight=eff_w)
        edges_payload.append(
            {
                "source": src,
                "target": dst,
                "prior_weight": round(prior_w, 3),
                "empirical_weight": round(emp_w, 3),
                "effective_weight": round(eff_w, 3),
                "mechanism": mech,
            }
        )

    out_strength = k_eff.sum(axis=0)
    in_strength = k_eff.sum(axis=1)
    nodes_payload = [
        {
            "id": sid,
            "label": SECTOR_BY_ID[sid]["label"],
            "short": SECTOR_BY_ID[sid]["short"],
            "critical": SECTOR_BY_ID[sid]["critical"],
            "rho": round(float(sector_rhos.get(sid, 0.0)), 3),
            "downstream_amplification": round(float(out_strength[i]), 3),
            "upstream_exposure": round(float(in_strength[i]), 3),
            "perron_vulnerability": round(float(dom_vec[i]), 3),
            "perron_source_risk": round(float(src_vec[i]), 3),
        }
        for i, sid in enumerate(SECTOR_IDS)
    ]

    if r_cascade >= 1.0:
        regime = "supercritical"
        interpretation = "Self-sustaining cross-sector failure cascades are mathematically possible."
    elif r_cascade >= 0.85:
        regime = "near_critical"
        interpretation = "System operates near branching criticality; major hub outages carry elevated spillover risk."
    else:
        regime = "subcritical"
        interpretation = "Dependent failure chains dampen on average."

    return {
        "r_cascade": round(r_cascade, 3),
        "prior_r_cascade": round(prior_radius, 3),
        "empirical_delta": round(r_cascade - prior_radius, 3),
        "empirical_blend_beta": beta,
        "kev_amplifier": round(kev_mult, 3),
        "regime": regime,
        "interpretation": interpretation,
        "matrix": np.round(k_eff, 4).tolist(),
        "sector_order": SECTOR_IDS,
        "nodes": nodes_payload,
        "edges": edges_payload,
    }


def simulate_cascade_shock(
    matrix: list[list[float]],
    origin_sector: str,
    initial_magnitude: float = 1.0,
    steps: int = 5,
) -> dict[str, Any]:
    """Propagate a shock wave v_{k+1} = K v_k starting from a chosen sector."""
    k = np.array(matrix, dtype=float)
    n = len(SECTOR_IDS)
    if origin_sector not in SECTOR_IDS:
        origin_sector = SECTOR_IDS[0]
    origin_idx = SECTOR_IDS.index(origin_sector)

    v = np.zeros(n, dtype=float)
    v[origin_idx] = max(0.1, float(initial_magnitude))
    cumulative = v.copy()
    generations = []

    for gen in range(steps + 1):
        generations.append(
            {
                "generation": gen,
                "total_wave_impact": round(float(v.sum()), 3),
                "affected_sectors_gt_015": int(np.sum(v >= 0.15)),
                "by_sector": {
                    SECTOR_IDS[i]: round(float(v[i]), 3) for i in range(n)
                },
            }
        )
        v = k @ v
        cumulative += v

    total_multiplier = float(cumulative.sum() / max(1e-6, initial_magnitude))
    most_hit = sorted(
        [
            {
                "sector_id": SECTOR_IDS[i],
                "label": SECTOR_BY_ID[SECTOR_IDS[i]]["label"],
                "cumulative_impact": round(float(cumulative[i]), 3),
            }
            for i in range(n)
        ],
        key=lambda x: x["cumulative_impact"],
        reverse=True,
    )
    return {
        "origin_sector": origin_sector,
        "origin_label": SECTOR_BY_ID[origin_sector]["label"],
        "initial_magnitude": round(float(initial_magnitude), 2),
        "total_cascade_multiplier": round(total_multiplier, 3),
        "generations": generations,
        "most_affected": most_hit[:6],
    }
