#!/usr/bin/env python3
"""
CecioClaw E2E Independent Test Runner.
Executes the requirement-driven, opaque-box E2E test suite (Tiers 1-4).
"""

import sys
import os
import argparse
import time
from pathlib import Path

# Safe console encoding on Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# Ensure project root and test directories are on sys.path
E2E_DIR = Path(__file__).resolve().parent
TEST_DIR = E2E_DIR.parent
ROOT_DIR = TEST_DIR.parent

for p in (str(TEST_DIR), str(ROOT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import test as _std_test
    import e2e as _e2e
    _std_test.e2e = _e2e
    sys.modules["test.e2e"] = _e2e
except Exception:
    pass

import pytest


FEATURE_NAME_MAP = {
    1: "Multi-Binary Engine Support",
    2: "GGUF Model Auto-Discovery",
    3: "Clean Process Termination",
    4: "Anti-Duplicate HTTP Probe",
    5: "API On-Demand Startup",
    6: "Model Hot-Swap",
    7: "Agnostic Fallback Routing",
    8: "Engine Master Switch",
    9: "Load vs Inference Separation",
    10: "Modular Provider Subsystem",
    11: "Inline System Notification Banners",
    12: "Port 8055 FastAPI Server",
    13: "Zero-npm SPA Dark Theme",
    14: "Header Bar & Quick Switcher",
    15: "Unified Chat Message Rendering",
    16: "Collapsible <think> Accordion",
    17: "VRAM vs RAM Layer Telemetry",
    18: "MoE Expert Residence & Misses",
    19: "KV Cache Telemetry & Attribution",
    20: "Model Library & Header Inspector",
    21: "HuggingFace GGUF Downloader",
    22: "Virtual Sandbox Environment",
    23: "Instant Agent Cloning",
    24: "Strict Default-Deny Boundary",
    25: "Context Path Decoupling",
    26: "Production Memory & Blackboard Immutability",
    27: "Minimal Workspace Template Seeding",
    28: "Test Suite Consolidation & Pytest Rooting",
}


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="CecioClaw Requirement-Driven E2E Test Runner (Tiers 1-4)"
    )
    parser.add_argument(
        "--tier",
        choices=["1", "2", "3", "4", "all"],
        default="all",
        help="Run specific test tier (1: Features, 2: Boundary, 3: Interactions, 4: Scenarios, all: Complete suite)",
    )
    parser.add_argument(
        "--feature",
        type=int,
        choices=range(1, 29),
        metavar="[1-28]",
        help="Filter execution to a specific feature number (1 to 28)",
    )
    parser.add_argument(
        "-k",
        "--keyword",
        type=str,
        default="",
        help="Pytest keyword expression to filter test cases",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Run pytest in verbose mode",
    )
    parser.add_argument(
        "-x",
        "--exitfirst",
        action="store_true",
        help="Exit pytest immediately on first failure",
    )
    return parser.parse_args()


def build_pytest_args(args):
    pytest_args = []

    if args.verbose:
        pytest_args.append("-v")
    else:
        pytest_args.append("-q")

    if args.exitfirst:
        pytest_args.append("-x")

    # Determine target directories or patterns
    if args.feature:
        feat_str = f"{args.feature:02d}"
        if args.tier in ("1", "all"):
            matched_t1 = list((E2E_DIR / "tier1_features").glob(f"test_feat_{feat_str}_*.py"))
            pytest_args.extend([str(m) for m in matched_t1])
        if args.tier in ("2", "all"):
            matched_t2 = list((E2E_DIR / "tier2_boundary").glob(f"test_boundary_{feat_str}_*.py"))
            pytest_args.extend([str(m) for m in matched_t2])

    else:
        if args.tier == "1":
            pytest_args.append(str(E2E_DIR / "tier1_features"))
        elif args.tier == "2":
            pytest_args.append(str(E2E_DIR / "tier2_boundary"))
        elif args.tier == "3":
            pytest_args.append(str(E2E_DIR / "tier3_interactions"))
        elif args.tier == "4":
            pytest_args.append(str(E2E_DIR / "tier4_scenarios"))
        else:
            pytest_args.append(str(E2E_DIR))

    if args.keyword:
        pytest_args.extend(["-k", args.keyword])

    return pytest_args


def print_banner(args):
    print("=" * 80)
    print(" [CecioClaw] End-to-End (E2E) Test Suite Runner")
    print(" Branch: feat/inference-studio-sandbox | Mode: Opaque-Box Requirement-Driven")
    print("=" * 80)
    tier_desc = {
        "all": "All Tiers (1: Features, 2: Boundary, 3: Interactions, 4: Scenarios)",
        "1": "Tier 1: Feature Coverage (>=5 test cases per feature)",
        "2": "Tier 2: Boundary & Corner Cases (limits, invalid inputs, edge cases)",
        "3": "Tier 3: Cross-Feature Interactions (pairwise component interactions)",
        "4": "Tier 4: Real-World Scenarios (complete end-to-end user workflows)",
    }
    print(f" Target Scope   : {tier_desc.get(args.tier, args.tier)}")
    if args.feature:
        print(f" Feature Filter : #{args.feature} -- {FEATURE_NAME_MAP.get(args.feature, 'Unknown')}")
    if args.keyword:
        print(f" Keyword Filter : '{args.keyword}'")
    print("=" * 80)


def main():
    args = parse_arguments()
    print_banner(args)

    pytest_args = build_pytest_args(args)
    t0 = time.time()
    exit_code = pytest.main(pytest_args)
    elapsed = time.time() - t0

    print("\n" + "=" * 80)
    if exit_code == 0:
        print(f" [PASS] ALL E2E TESTS PASSED in {elapsed:.2f}s")
    else:
        print(f" [FAIL] E2E TESTS COMPLETED WITH FAILURES (Exit code: {exit_code}) in {elapsed:.2f}s")
    print("=" * 80)

    sys.exit(exit_code)



if __name__ == "__main__":
    main()
