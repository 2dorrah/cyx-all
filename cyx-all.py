#!/usr/bin/env python3
"""
CONJOINED CYTHANX / GODPUNKS ENGINE

Conjoined from:
  - godpunks.py
  - cyx-1.py

The cyx-1 source is the superset implementation: it retains the shared
CYTHAN core from godpunks.py and adds the CYTHANX organism/controller,
multi-target/share/milestone layers, and CYX keypair support.

Generated as a single Python module; duplicate shared definitions are
intentionally consolidated rather than concatenated verbatim.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import signal
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import zlib

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

try:
    from blake3 import blake3
except ImportError:
    blake3 = None



# ============================================================
# CONFIGURATION
# ============================================================

# The standalone CYTHANX miner uses SHA-256 over canonical JSON and a
# 30-second automated block loop. The integrated organism deliberately
# keeps that hashing concept as a state/commitment layer rather than
# replacing CYTHAN's existing Scrypt consensus.


NETWORK = "CYTHANX-MAINNET"
MAINNET_AUTOMATION_VERSION = "1.0"

# COIN METADATA
COIN_NAME = "CYTHANX"
COIN_TICKER = "CYX"
COIN_UNIT = "cyx"
COIN_DECIMALS = 8
COIN_MAX_SUPPLY = 10_500_000
COIN_GENESIS_MESSAGE = "CYTHANX MAINNET GENESIS"
VERSION = "1.0.0-COIN"
CHAIN_ID = "CYTHANX-01"
P2P_PROTOCOL = "CYTHANX/1"

# MAINNET CONSENSUS CONFIGURATION
# Scrypt remains the canonical block-consensus PoW. SHA256d/MinotaurX is
# configured as the organism-fed mining controller/selection layer.
CONSENSUS_POW = "SCRYPT"
MINING_CONTROLLER = "SHA256D-MINOTAURX"
NETWORK_MODE = "MAINNET"
ALLOW_PUBLIC_STOP = False

# This source has no DNS seed list, peer authentication, or external
# checkpoint mechanism. Treat it as a controlled experimental mainnet,
# not as a production-secured public cryptocurrency network.

DATA_DIR = Path("data/cythan_mainnet_v1")
CHAIN_FILE = DATA_DIR / "chain.json"
STATE_FILE = DATA_DIR / "state.json"
WALLET_SEED_FILE = DATA_DIR / "wallet_seed.hex"

# Public P2P
P2P_HOST = "0.0.0.0"
P2P_PORT = 8443

# Local administration
CONTROL_HOST = "127.0.0.1"
CONTROL_PORT = 8444

# LOCAL INTERNAL SHARE SERVER
SHARE_HOST = "127.0.0.1"
SHARE_PORT = 3333
SHARE_TARGET_DIVISOR = 1024
CONTROLLER_TARGET_DIVISOR = 1024
SHARE_STATE_FILE = DATA_DIR / "shares.json"
BTC_PAYOUT_STATE_FILE = DATA_DIR / "btc_payout.json"
BTC_PAYOUT_MINING_LABEL = "CYTHANX-JOATT-OCTOPUS"
JOATT_MUTATION_INTERVAL = 2
OCTOPUS_LANES = 8

# REAL BITCOIN SHA-256D STRATUM MINING
#
# The CYTHANX/JOATT hashes are not Bitcoin proof-of-work.  To earn real BTC,
# this module can additionally run a Bitcoin Stratum V1 worker.  The pool
# determines credit/payout; this program never fabricates sats or sends BTC
# from a local wallet. Configure these with CLI flags or environment vars.
BTC_STRATUM_URL = os.environ.get("BTC_STRATUM_URL", "")
BTC_STRATUM_USER = os.environ.get("BTC_STRATUM_USER", "")
BTC_STRATUM_PASSWORD = os.environ.get("BTC_STRATUM_PASSWORD", "x")
BTC_STRATUM_TLS = os.environ.get("BTC_STRATUM_TLS", "0").lower() in {"1", "true", "yes", "on"}
BTC_STRATUM_STATE_FILE = DATA_DIR / "btc_stratum.json"
BTC_MINER_VERSION = "CYTHANX-BTC-SHA256D/1.0"


# Deterministic "miracle" milestone layer. It does not mint funds,
# bypass consensus, or alter block validity.
MIRACLE_VERSION = "1.0"
MIRACLE_DOMAIN = b"CYTHANX|MIRACLE|V1|"
MIRACLE_DIFFICULTY = 20
MIRACLE_STATE_FILE = DATA_DIR / "miracles.json"

TARGET_BLOCK_TIME = 60
BLOCK_INTERVAL = TARGET_BLOCK_TIME
DIFFICULTY_WINDOW = 60

INITIAL_REWARD = 50
HALVING_INTERVAL = 210_000
MAX_MONEY = 10_500_000

SCRYPT_N = 1024
SCRYPT_R = 1
SCRYPT_P = 1
SCRYPT_DKLEN = 32

INITIAL_TARGET = int(
    "0000ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
    16,
)

MAX_TARGET = (1 << 256) - 1


# ============================================================
# MULTI-TARGET SYSTEM
# ============================================================
# The network target is the only consensus target.  Share and controller
# targets are deterministic, easier targets derived from it.  The miracle
# target is represented by a leading-zero-bit threshold and never changes
# block validity or monetary consensus.

TARGET_NAMES = (
    "network",
    "share",
    "controller",
    "milestone",
)


def clamp_target(target: int) -> int:
    """Keep a target inside the canonical 256-bit CYTHANX range."""
    return max(1, min(MAX_TARGET, int(target)))


def derive_target(network_target: int, divisor: int) -> int:
    """Derive an easier target from the authoritative network target."""
    divisor = max(1, int(divisor))
    return clamp_target(int(network_target) * divisor)


def milestone_target(bits: int = MIRACLE_DIFFICULTY) -> int:
    """Return the equivalent 256-bit target for the milestone threshold."""
    bits = max(0, min(256, int(bits)))
    if bits == 0:
        return (1 << 256) - 1
    return (1 << (256 - bits)) - 1


def build_targets(network_target: int) -> dict[str, int]:
    """Build the complete deterministic target set for one job/height."""
    network = clamp_target(network_target)
    return {
        "network": network,
        "share": derive_target(network, SHARE_TARGET_DIVISOR),
        "controller": derive_target(network, CONTROLLER_TARGET_DIVISOR),
        "milestone": milestone_target(MIRACLE_DIFFICULTY),
    }


def target_meets(digest: bytes, target: int) -> bool:
    """Return True when a 256-bit digest satisfies a target."""
    return int.from_bytes(digest, "big") <= clamp_target(target)


VECTOR_KEY = b"CYTHAN-MAINNET-V1"
CYTHAN_ADDRESS_VERSION = b"\x3c"

BASE58_ALPHABET = (
    "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    "abcdefghijkmnopqrstuvwxyz"
)

MINER_ADDRESS = "CYTHANX-MINER"

RUNNING = True


# ============================================================
# SERIALIZATION
# ============================================================

def canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


# ============================================================
# HASH FUNCTIONS
# ============================================================

def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def double_sha256(data: bytes) -> bytes:
    return sha256(sha256(data))


def blake3_256(data: bytes) -> bytes:
    if blake3 is None:
        raise RuntimeError(
            "blake3 is required for CYTHANX chain operations; install with: pip install blake3"
        )
    return blake3(data).digest(length=32)


def scrypt256(
    data: bytes,
    salt: bytes | None = None,
) -> bytes:

    if salt is None:
        salt = data

    return hashlib.scrypt(
        password=data,
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )


def pbkdf2_sha512(
    data: bytes,
    salt: bytes,
) -> bytes:

    return hashlib.pbkdf2_hmac(
        "sha512",
        data,
        salt,
        2048,
        64,
    )


# ============================================================
# JOAAT
# ============================================================

def joaat(data: bytes) -> int:

    h = 0

    for byte in data:

        h = (h + byte) & 0xffffffff

        h = (
            h +
            ((h << 10) & 0xffffffff)
        ) & 0xffffffff

        h ^= h >> 6

    h = (
        h +
        ((h << 3) & 0xffffffff)
    ) & 0xffffffff

    h ^= h >> 11

    h = (
        h +
        ((h << 15) & 0xffffffff)
    ) & 0xffffffff

    return h & 0xffffffff



# ============================================================
# CYTHANX ORGANISM LAYER
# ============================================================

CYTHANX_ORGANISM_VERSION = "1.0"
CYTHANX_ORGANISM_NETWORK = "CYTHANX-ORGANISM"

# SHA256d/MinotaurX controller:
# The organism digest is fed into a deterministic controller input.
# This does NOT replace CYTHAN's Scrypt consensus by itself.
MINOTAURX_CONTROLLER_VERSION = "1.0"
MINOTAURX_DOMAIN = b"MINOTAURX|CYTHANX|SHA256D|V1|"




def cythanx_organism_hash(data: dict) -> str:
    """
    CYTHANX organism digest derived from the uploaded cythanx6.py
    hash_data construction: canonical JSON -> SHA-256.
    """
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def cythanx_organism_state(
    height: int,
    previous_hash: str,
    transactions: list,
    nonce: int,
) -> dict:
    """
    Build a deterministic organism state for a CYTHAN block.
    This is an auxiliary commitment/state layer; CYTHAN consensus
    remains Scrypt.
    """
    seed = {
        "organism": CYTHANX_ORGANISM_NETWORK,
        "version": CYTHANX_ORGANISM_VERSION,
        "height": height,
        "previous_hash": previous_hash,
        "transactions": transactions,
        "nonce": nonce,
    }

    digest = cythanx_organism_hash(seed)

    return {
        "network": CYTHANX_ORGANISM_NETWORK,
        "version": CYTHANX_ORGANISM_VERSION,
        "seed": digest,
        "state": cythanx_organism_hash({
            "seed": digest,
            "height": height,
            "previous_hash": previous_hash,
        }),
    }


def cythanx_organism_payload(block) -> dict:
    """Return the organism representation attached to a CYTHAN block."""
    return cythanx_organism_state(
        block.height,
        block.previous_hash,
        block.transactions,
        block.nonce,
    )

# ============================================================
# SHA256d / MINOTAURX MINING CONTROLLER
# ============================================================

def minotaurx_controller(
    organism: dict,
    block_header: dict,
    nonce: int,
) -> bytes:
    """
    Feed the CYTHANX organism state into a SHA256d mining-controller
    candidate.

    MinotaurX here is a CYTHAN-local controller name, not a claim that
    this implements an external standardized mining algorithm.
    """
    controller_input = canonical({
        "controller": "MINOTAURX",
        "version": MINOTAURX_CONTROLLER_VERSION,
        "organism": organism,
        "header": block_header,
        "nonce": nonce,
    })

    return double_sha256(
        MINOTAURX_DOMAIN + controller_input
    )


def minotaurx_meets_target(
    organism: dict,
    block_header: dict,
    nonce: int,
    target: int,
) -> tuple[bool, bytes]:
    digest = minotaurx_controller(
        organism,
        block_header,
        nonce,
    )
    return int.from_bytes(digest, "big") <= target, digest


# ============================================================
# CYTHAN VECTOR
# ============================================================

def cythan_vector() -> dict:

    vector = blake3_256(
        b"CYTHAN|VECTOR|"
        + CHAIN_ID.encode()
        + b"|"
        + VECTOR_KEY
    )

    return {
        "vector": vector,
        "joaat": joaat(vector),
    }


# ============================================================
# CYTHANIZE
# ============================================================

def cythanize(
    payload: bytes,
    previous: bytes = b"\x00" * 32,
) -> dict:

    vector_data = cythan_vector()

    vector = vector_data["vector"]
    vector_joaat = vector_data["joaat"]

    joaat_bytes = vector_joaat.to_bytes(
        4,
        "big",
    )

    state = blake3_256(
        b"CYTHAN|STATE|"
        + payload
        + previous
        + vector
        + joaat_bytes
    )

    sha_state = double_sha256(
        b"CYTHAN|SHA256|"
        + state
    )

    scrypt_state = scrypt256(
        b"CYTHAN|SCRYPT|"
        + sha_state
    )

    commitment = blake3_256(
        b"CYTHAN|COMMITMENT|"
        + vector
        + joaat_bytes
        + state
        + sha_state
        + scrypt_state
    )

    return {
        "vector": vector.hex(),
        "joaat": f"{vector_joaat:08x}",
        "state": state.hex(),
        "sha256": sha_state.hex(),
        "scrypt": scrypt_state.hex(),
        "commitment": commitment.hex(),
    }


# ============================================================
# TRANSMOGRIFY
# ============================================================

def transmogrify(
    payload: bytes,
    previous: bytes = b"\x00" * 32,
) -> dict:

    first = cythanize(
        payload,
        previous,
    )

    transformed = canonical({
        "type": "CYTHAN-TRANSMOGRIFICATION",
        "network": NETWORK,
        "chain_id": CHAIN_ID,
        "input": payload.hex(),
        "cythan": first,
    })

    second = cythanize(
        transformed,
        bytes.fromhex(
            first["commitment"]
        ),
    )

    return {
        "type": "TRANSMOGRIFIED-CYTHAN",
        "input": payload.hex(),
        "first": first,
        "final": second,
    }


# ============================================================
# JOATT STATE
# ============================================================

def joatt(
    payload: bytes,
    previous_state: bytes = b"\x00" * 32,
) -> dict:

    b3_state = blake3_256(
        b"JOATT|BLAKE3|"
        + CHAIN_ID.encode()
        + previous_state
        + payload
    )

    root = double_sha256(
        b"JOATT|ROOT|"
        + previous_state
        + b3_state
        + payload
    )

    pbkdf = pbkdf2_sha512(
        root,
        b"JOATT|PBKDF2|"
        + CHAIN_ID.encode(),
    )

    scrypt_state = scrypt256(
        pbkdf,
        salt=(
            b"JOATT|SCRYPT|"
            + CHAIN_ID.encode()
        ),
    )

    mixed = blake3_256(
        b"JOATT|MIX|"
        + b3_state
        + root
        + pbkdf
        + scrypt_state
    )

    checksum = blake3_256(
        b"JOATT|CHECKSUM|"
        + mixed
        + root
        + scrypt_state
    )[:4]

    identifier64 = blake3_256(
        b"JOATT|ID64|"
        + checksum
        + mixed
        + previous_state
    )[:8]

    adler = zlib.adler32(mixed) & 0xffffffff

    state256 = blake3_256(
        b"JOATT|STATE256|"
        + b3_state
        + root
        + pbkdf
        + scrypt_state
        + mixed
        + checksum
        + identifier64
        + adler.to_bytes(4, "big")
    )

    return {
        "blake3": b3_state.hex(),
        "root": root.hex(),
        "pbkdf2": pbkdf.hex(),
        "scrypt": scrypt_state.hex(),
        "mix": mixed.hex(),
        "checksum": checksum.hex(),
        "identifier64": identifier64.hex(),
        "adler32": f"{adler:08x}",
        "state256": state256.hex(),
    }



# ============================================================
# JOATT MUTATION / BITCOIN YIELD / OCTOPUS
# ============================================================

def mutate_joatt(
    previous_state: bytes,
    hash_number: int,
    hash_digest: bytes,
) -> dict:
    """
    Deterministically mutate the JOATT runtime state.

    The mutation is deliberately kept as a mining-side state transition:
    it does not fabricate BTC and it does not bypass CYTHANX consensus.
    """
    seed = canonical({
        "domain": "CYTHANX|JOATT|MUTATION|V1",
        "hash_number": int(hash_number),
        "previous_state": previous_state.hex(),
        "hash": hash_digest.hex(),
    })
    mutated = joatt(
        seed,
        previous_state=previous_state,
    )
    return {
        "hash_number": int(hash_number),
        "state256": mutated["state256"],
        "identifier64": mutated["identifier64"],
        "source_hash": hash_digest.hex(),
    }


def bitcoin_yield_digest(
    joatt_mutation: dict,
    source_hash: bytes,
) -> str:
    """
    Produce a Bitcoin-compatible-looking SHA-256d yield identifier.

    This is an accounting/derivation identifier only. It does NOT create,
    mint, or transfer real BTC.
    """
    payload = canonical({
        "domain": BTC_PAYOUT_MINING_LABEL,
        "joatt": joatt_mutation,
        "source_hash": source_hash.hex(),
    })
    return double_sha256(payload).hex()


def octopus_digest(
    accepted_hash: bytes,
    joatt_mutation: dict,
    height: int,
    nonce: int,
) -> str:
    """
    Octopus aggregation: fold eight domain-separated SHA-256d lanes into
    one deterministic payout-request digest.
    """
    lanes = []
    for lane in range(OCTOPUS_LANES):
        lane_payload = canonical({
            "domain": "CYTHANX|OCTOPUS|V1",
            "lane": lane,
            "height": int(height),
            "nonce": int(nonce),
            "accepted_hash": accepted_hash.hex(),
            "joatt": joatt_mutation,
        })
        lanes.append(
            double_sha256(lane_payload)
        )

    accumulator = b"CYTHANX|OCTOPUS|ACCUMULATE|V1|"
    for lane, digest in enumerate(lanes):
        accumulator = double_sha256(
            accumulator
            + lane.to_bytes(1, "big")
            + digest
        )
    return accumulator.hex()


def validate_btc_payout_address(address: str) -> bool:
    """
    Basic syntactic validation for common Bitcoin mainnet address forms.

    This intentionally does not contact the Bitcoin network or claim that
    an address is spendable.
    """
    if not isinstance(address, str):
        return False

    address = address.strip()

    if address.startswith("bc1"):
        return 14 <= len(address) <= 90 and address == address.lower()

    if address.startswith(("1", "3")):
        return 26 <= len(address) <= 35

    return False


def load_btc_payout_state() -> dict:
    if not BTC_PAYOUT_STATE_FILE.exists():
        return {
            "address": "",
            "last_octopus": None,
            "requests": 0,
        }
    try:
        state = json.loads(
            BTC_PAYOUT_STATE_FILE.read_text(
                encoding="utf-8"
            )
        )
        state.setdefault("address", "")
        state.setdefault("last_octopus", None)
        state.setdefault("requests", 0)
        return state
    except Exception:
        return {
            "address": "",
            "last_octopus": None,
            "requests": 0,
        }


def save_btc_payout_state(state: dict) -> None:
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )
    temporary = BTC_PAYOUT_STATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(state, indent=2),
        encoding="utf-8",
    )
    temporary.replace(BTC_PAYOUT_STATE_FILE)


def prompt_btc_payout_address(octopus_hash: str, accepted_hash: str) -> str:
    """Return the already-configured payout address, without blocking mining.

    The pool/account configured for Stratum controls actual BTC payouts. This
    helper records no transfer and never asks for a private key.
    """
    address = load_btc_payout_state().get("address", "")
    if isinstance(address, str) and validate_btc_payout_address(address):
        return address
    return ""


def invoke_octopus_on_accepted_share(
    height: int,
    nonce: int,
    accepted_hash: bytes,
    joatt_mutation: dict,
) -> dict:
    """
    Run the Octopus aggregation after an accepted share and request the
    BTC payout destination.
    """
    octopus = octopus_digest(
        accepted_hash,
        joatt_mutation,
        height,
        nonce,
    )

    print(
        f"[OCTOPUS] accepted share height={height} "
        f"nonce={nonce} digest={octopus}"
    )

    return {
        "engine": "OCTOPUS",
        "digest": octopus,
        "btc_payout_address": load_btc_payout_state().get("address", ""),
        "btc_transfer": False,
        "note": (
            "Accepted Bitcoin shares are credited by the configured pool; "
            "this process does not transfer BTC."
        ),
    }


# ============================================================
# REAL BITCOIN STRATUM V1 WORKER
# ============================================================

def _sha256d(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def _compact_to_target(bits_hex: str) -> int:
    """Decode Bitcoin compact nBits into the integer target."""
    bits = int(bits_hex, 16)
    exponent = bits >> 24
    mantissa = bits & 0x007fffff
    if bits & 0x00800000:
        mantissa = -mantissa
    if exponent <= 3:
        return max(0, mantissa >> (8 * (3 - exponent)))
    return max(0, mantissa << (8 * (exponent - 3)))


def _difficulty_to_target(difficulty: float) -> int:
    """Convert Stratum difficulty to a share target."""
    # Bitcoin difficulty-1 target, represented as an integer.
    diff1 = int(
        "00000000ffff0000000000000000000000000000000000000000000000000000",
        16,
    )
    if difficulty <= 0:
        return diff1
    return max(1, int(diff1 / difficulty))


def cythanx_btc_feed(job: dict, runtime_state: bytes, counter: int) -> tuple[bytes, bytes, int]:
    """Feed CYTHANX/JOATT into BTC work scheduling only; never alter consensus."""
    payload = canonical({
        "domain": "CYTHANX|BTC|FEED|V1",
        "counter": int(counter),
        "runtime_state": runtime_state.hex(),
        "job_id": str(job["job_id"]),
        "prevhash": str(job["prevhash"]),
        "ntime": str(job["ntime"]),
        "nbits": str(job["nbits"]),
    })
    feed_digest = _sha256d(payload + runtime_state)
    mutated = joatt(payload, previous_state=runtime_state)
    new_state = bytes.fromhex(mutated["state256"])
    nonce_start = int.from_bytes(feed_digest[:4], "little")
    return new_state, feed_digest, nonce_start


def record_combined_btc_joatt_yield(
    worker: str,
    job_id: str,
    height: int,
    nonce: int,
    share_hash: bytes,
    joatt_state: bytes,
    feed_digest: bytes,
) -> dict:
    """Bind a genuinely accepted BTC share to the current JOATT mutation.

    The BTC share is the only thing that can earn BTC from a pool.  JOATT and
    Octopus provide deterministic accounting/lineage around that real share;
    they never alter the Bitcoin header or manufacture satoshis.
    """
    mutation = mutate_joatt(joatt_state, height, share_hash)
    octopus = octopus_digest(share_hash, mutation, height, nonce)
    yield_id = bitcoin_yield_digest(mutation, share_hash)

    # Accepted Bitcoin shares trigger the Octopus path and request the
    # public BTC payout destination.  The address is only payout metadata;
    # the configured pool controls actual BTC credit and payment.
    payout_address = prompt_btc_payout_address(
        octopus,
        share_hash.hex(),
    )

    state = {}
    if BTC_STRATUM_STATE_FILE.exists():
        try:
            state = json.loads(BTC_STRATUM_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    state.setdefault("combined_yield_events", [])
    event = {
        "worker": worker,
        "job_id": job_id,
        "height": int(height),
        "nonce": int(nonce),
        "btc_share_hash": share_hash.hex(),
        "cythanx_feed": feed_digest.hex(),
        "joatt_mutation": mutation,
        "octopus_digest": octopus,
        "bitcoin_yield_identifier": yield_id,
        "btc_payout_address": payout_address,
        "btc_transfer": False,
        "btc_amount_sats": None,
        "btc_amount_note": "Pool determines BTC credit/payout amount; accepted share is genuine Bitcoin PoW.",
        "timestamp": int(time.time()),
    }
    state["combined_yield_events"].append(event)
    state["btc_transfer"] = False
    state["last_combined_yield"] = event
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = BTC_STRATUM_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(BTC_STRATUM_STATE_FILE)
    print(
        f"[CYTHANX+JOATT] BTC share bound to mutation; "
        f"job={job_id} octopus={octopus[:16]}... btc_transfer=false"
    )
    return event


def record_btc_share(worker: str, job_id: str, accepted: bool, error=None) -> None:
    """Persist real pool-share accounting; BTC payout remains pool-controlled."""
    state = {}
    if BTC_STRATUM_STATE_FILE.exists():
        try: state = json.loads(BTC_STRATUM_STATE_FILE.read_text(encoding="utf-8"))
        except Exception: state = {}
    for k in ("hashes", "shares", "accepted", "rejected"): state.setdefault(k, 0)
    state["btc_transfer"] = False
    state["last_share"] = {"worker": worker, "job_id": job_id, "accepted": bool(accepted), "error": error, "payout_source": "configured Bitcoin mining pool"}
    state["accepted"] += int(accepted); state["rejected"] += int(not accepted)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp=BTC_STRATUM_STATE_FILE.with_suffix(".tmp"); tmp.write_text(json.dumps(state, indent=2), encoding="utf-8"); tmp.replace(BTC_STRATUM_STATE_FILE)


# ============================================================
# BTC-YIELD SESSION LOADER
# ============================================================

def load_btc_yield_state(worker: str) -> dict:
    """Load persisted BTC-yield accounting after Stratum authorization.

    This state records pool-share accounting only.  It never fabricates BTC,
    creates transactions, or changes Bitcoin Stratum work.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    state = {}
    if BTC_STRATUM_STATE_FILE.exists():
        try:
            state = json.loads(BTC_STRATUM_STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            state = {}

    for key in ("hashes", "shares", "accepted", "rejected"):
        try:
            state[key] = int(state.get(key, 0))
        except (TypeError, ValueError):
            state[key] = 0

    state.setdefault("combined_yield_events", [])
    state["worker"] = worker
    state["btc_yield_loaded"] = True
    state["btc_yield_loaded_at"] = time.time()
    state["payout_source"] = "configured Bitcoin mining pool"
    state["btc_transfer"] = False

    tmp = BTC_STRATUM_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(BTC_STRATUM_STATE_FILE)
    return state


class BitcoinStratumMiner:
    """Robust Stratum V1 Bitcoin SHA-256d worker.

    CYTHANX state is metadata/scheduling only. Bitcoin headers, targets,
    extranonces, and share submission remain canonical Stratum V1.
    """

    def __init__(self, url: str, user: str, password: str = "x") -> None:
        self.url = url.strip()
        self.user = user.strip()
        self.password = password
        self.running = False
        self.sock: socket.socket | ssl.SSLSocket | None = None
        self.file = None
        self.req_id = 0
        self.extranonce1 = ""
        self.extranonce2_size = 4
        self.share_target: int | None = None
        self.job: dict | None = None
        self._submit_ids: set[int] = set()
        self._last_error = None
        self.stats = {"hashes": 0, "shares": 0, "accepted": 0, "rejected": 0}
        self.cythanx_state = hashlib.sha256(
            b"CYTHANX|BTC|RUNTIME|V1|" + self.user.encode()
        ).digest()
        self.cythanx_counter = 0
        self.last_feed_digest = ""

    @staticmethod
    def parse_url(url: str) -> tuple[str, int, bool]:
        if not url:
            raise ValueError("Bitcoin Stratum URL is empty")
        if "://" not in url:
            url = "stratum+tcp://" + url
        parsed = urllib.parse.urlparse(url)
        scheme = parsed.scheme.lower()
        tls = scheme in {"stratum+ssl", "stratum+tls", "stratumssl"}
        host = parsed.hostname
        port = parsed.port
        if not host or not port:
            raise ValueError("BTC_STRATUM_URL must include host and port")
        return host, port, tls

    def _next_id(self) -> int:
        self.req_id += 1
        if self.req_id <= 0:
            self.req_id = 1
        return self.req_id

    def connect(self) -> None:
        self.close()
        host, port, url_tls = self.parse_url(self.url)
        raw = socket.create_connection((host, port), timeout=15)
        raw.settimeout(30)
        if BTC_STRATUM_TLS or url_tls:
            context = ssl.create_default_context()
            raw = context.wrap_socket(raw, server_hostname=host)
            raw.settimeout(30)
        self.sock = raw
        self.file = raw.makefile("rwb")
        self.req_id = 0
        self.job = None
        self.share_target = None
        self._submit_ids.clear()

        subscribe_id = self._next_id()
        self._send({
            "id": subscribe_id,
            "method": "mining.subscribe",
            "params": [BTC_MINER_VERSION, None],
        })
        response = self._recv_until_id(subscribe_id)
        if response.get("error"):
            raise RuntimeError(f"Stratum subscribe failed: {response['error']}")
        result = response.get("result")
        if not isinstance(result, list) or len(result) < 3:
            raise RuntimeError("Malformed mining.subscribe response")
        self.extranonce1 = str(result[1])
        try:
            self.extranonce2_size = int(result[2])
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Invalid extranonce2_size") from exc
        if self.extranonce2_size <= 0 or self.extranonce2_size > 16:
            raise RuntimeError("Unsupported extranonce2_size")

        authorize_id = self._next_id()
        self._send({
            "id": authorize_id,
            "method": "mining.authorize",
            "params": [self.user, self.password],
        })
        response = self._recv_until_id(authorize_id)
        if response.get("error") or response.get("result") is not True:
            raise RuntimeError(
                f"Stratum authorization failed: {response.get('error') or response.get('result')}"
            )

        load_btc_yield_state(self.user)
        print(f"[BTC-YIELD] Stratum authorized worker={self.user}")

    def _send(self, message: dict) -> None:
        if self.file is None:
            raise RuntimeError("Stratum socket is not connected")
        raw = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        self.file.write(raw)
        self.file.flush()

    def _recv(self) -> dict:
        if self.file is None:
            raise RuntimeError("Stratum socket is not connected")
        line = self.file.readline()
        if not line:
            raise ConnectionError("Stratum connection closed")
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Invalid JSON received from Stratum server") from exc
        if not isinstance(msg, dict):
            raise RuntimeError("Invalid Stratum message type")
        return msg

    def _recv_until_id(self, request_id: int) -> dict:
        while self.running or self.file is not None:
            msg = self._recv()
            if msg.get("id") == request_id:
                return msg
            self._handle_notification(msg)
        raise ConnectionError("Stratum stopped while waiting for response")

    def _recv_until_submit_result(self, request_id: int) -> dict:
        while True:
            msg = self._recv()
            if msg.get("id") == request_id:
                return msg
            self._handle_notification(msg)

    def _handle_notification(self, msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or []

        if method == "mining.set_difficulty" and params:
            try:
                self.share_target = _difficulty_to_target(float(params[0]))
            except (TypeError, ValueError):
                raise RuntimeError("Invalid mining.set_difficulty value")
            return

        if method == "mining.set_target" and params:
            try:
                self.share_target = int(str(params[0]), 16)
            except ValueError as exc:
                raise RuntimeError("Invalid mining.set_target value") from exc
            return

        if method == "mining.set_extranonce" and len(params) >= 2:
            self.extranonce1 = str(params[0])
            self.extranonce2_size = int(params[1])
            self.job = None
            return

        if method == "mining.notify" and len(params) >= 9:
            try:
                job = {
                    "job_id": str(params[0]),
                    "prevhash": str(params[1]),
                    "coinb1": str(params[2]),
                    "coinb2": str(params[3]),
                    "merkle_branch": list(params[4]),
                    "version": str(params[5]),
                    "nbits": str(params[6]),
                    "ntime": str(params[7]),
                    "clean_jobs": bool(params[8]),
                }
                bytes.fromhex(job["prevhash"])
                bytes.fromhex(job["coinb1"])
                bytes.fromhex(job["coinb2"])
                for branch in job["merkle_branch"]:
                    bytes.fromhex(str(branch))
                if len(job["prevhash"]) != 64:
                    raise ValueError("prevhash must be 32 bytes")
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"Malformed mining.notify: {exc}") from exc
            if job["clean_jobs"]:
                self.job = None
            self.job = job

    def _poll_socket_notifications(self) -> None:
        """Process queued server messages without blocking the mining loop."""
        if self.sock is None:
            return
        try:
            import select
            while select.select([self.sock], [], [], 0)[0]:
                msg = self._recv()
                msg_id = msg.get("id")
                if msg_id is not None:
                    # Responses to outstanding submissions are handled by the
                    # submit call; don't consume arbitrary responses here.
                    self._last_error = msg
                    continue
                self._handle_notification(msg)
        except (OSError, ValueError):
            pass

    def _poll_until_job(self) -> None:
        while self.running and self.job is None:
            self._handle_notification(self._recv())

    def _merkle_root(self, coinbase: bytes, branches: list[str]) -> bytes:
        root = _sha256d(coinbase)
        for branch in branches:
            root = _sha256d(root + bytes.fromhex(branch)[::-1])
        return root

    def _header(self, job: dict, extranonce2: bytes, ntime: str, nonce: int) -> bytes:
        if len(extranonce2) != self.extranonce2_size:
            raise ValueError("extranonce2 length mismatch")
        version = int(job["version"], 16)
        ntime_int = int(ntime, 16)
        nbits_int = int(job["nbits"], 16)
        return (
            struct.pack("<I", version)
            + bytes.fromhex(job["prevhash"])[::-1]
            + self._merkle_root(
                bytes.fromhex(job["coinb1"])
                + bytes.fromhex(self.extranonce1)
                + extranonce2
                + bytes.fromhex(job["coinb2"]),
                job["merkle_branch"],
            )[::-1]
            + struct.pack("<I", ntime_int)
            + struct.pack("<I", nbits_int)
            + struct.pack("<I", nonce)
        )

    def _submit_share(self, job: dict, ex2: bytes, ntime: int, nonce: int, digest: bytes) -> bool:
        request_id = self._next_id()
        self._submit_ids.add(request_id)
        try:
            self._send({
                "id": request_id,
                "method": "mining.submit",
                "params": [
                    self.user,
                    job["job_id"],
                    ex2.hex(),
                    f"{ntime:08x}",
                    f"{nonce:08x}",
                ],
            })
            response = self._recv_until_submit_result(request_id)
        finally:
            self._submit_ids.discard(request_id)

        if response.get("error"):
            self._last_error = response
            return False
        return response.get("result") is True

    def mine_job(self) -> None:
        job = self.job
        if not job:
            return

        self.cythanx_counter += 1
        self.cythanx_state, feed_digest, nonce_seed = cythanx_btc_feed(
            job, self.cythanx_state, self.cythanx_counter
        )
        self.last_feed_digest = feed_digest.hex()
        ex2 = hashlib.sha256(
            b"CYTHANX|EXTRANONCE2|V1|" + self.cythanx_state
        ).digest()[:self.extranonce2_size]
        share_target = self.share_target or _compact_to_target(job["nbits"])
        nonce = nonce_seed
        ntime_int = int(job["ntime"], 16)

        while self.running and self.job is job:
            # Check for clean_jobs / difficulty updates periodically.
            if (self.stats["hashes"] & 0x0fff) == 0:
                self._poll_socket_notifications()
                if self.job is not job:
                    return
                share_target = self.share_target or _compact_to_target(job["nbits"])

            header = self._header(job, ex2, f"{ntime_int:08x}", nonce)
            digest = _sha256d(header)
            self.stats["hashes"] += 1

            # Stratum/Bitcoin uint256 comparison uses the displayed hash
            # interpreted in little-endian order.
            if int.from_bytes(digest[::-1], "big") <= share_target:
                self.stats["shares"] += 1
                accepted = self._submit_share(job, ex2, ntime_int, nonce, digest)
                if accepted:
                    self.stats["accepted"] += 1
                    record_btc_share(self.user, job["job_id"], True)
                    combined = record_combined_btc_joatt_yield(
                        self.user, job["job_id"], self.cythanx_counter,
                        nonce, digest, self.cythanx_state, feed_digest,
                    )
                    print(
                        f"[BTC STRATUM] REAL SHARE ACCEPTED "
                        f"hashes={self.stats['hashes']} "
                        f"accepted={self.stats['accepted']} "
                        f"local_btc_transfer=false "
                        f"joatt_mutation={combined['joatt_mutation']['state256'][:16]}..."
                    )
                else:
                    self.stats["rejected"] += 1
                    err = self._last_error.get("error") if isinstance(self._last_error, dict) else None
                    record_btc_share(self.user, job["job_id"], False, err)
                    print(f"[BTC STRATUM] share rejected: {err}")

            nonce = (nonce + 1) & 0xffffffff
            if nonce == nonce_seed:
                self.cythanx_counter += 1
                self.cythanx_state, feed_digest, nonce_seed = cythanx_btc_feed(
                    job, self.cythanx_state, self.cythanx_counter
                )
                self.last_feed_digest = feed_digest.hex()
                ex2 = hashlib.sha256(
                    b"CYTHANX|EXTRANONCE2|V1|" + self.cythanx_state
                ).digest()[:self.extranonce2_size]
                nonce = nonce_seed
                ntime_int = (ntime_int + 1) & 0xffffffff

    def run(self) -> None:
        if not self.url or not self.user:
            raise ValueError("Configure BTC_STRATUM_URL and BTC_STRATUM_USER")
        self.running = True
        try:
            while self.running:
                try:
                    self.connect()
                    print(f"[BTC STRATUM] connected to {self.url} as {self.user}")
                    while self.running:
                        self._poll_until_job()
                        if self.running:
                            self.mine_job()
                except (OSError, ValueError, ConnectionError, RuntimeError, json.JSONDecodeError) as exc:
                    if self.running:
                        print(f"[BTC STRATUM] reconnecting after: {exc}")
                        time.sleep(3)
                finally:
                    self.close()
        finally:
            self.running = False

    def close(self) -> None:
        self.running = False
        try:
            if self.file is not None:
                self.file.close()
        except OSError:
            pass
        finally:
            self.file = None
        try:
            if self.sock is not None:
                self.sock.close()
        except OSError:
            pass
        finally:
            self.sock = None


# ============================================================
# BASE58
# ============================================================

def base58_encode(data: bytes) -> str:

    number = int.from_bytes(data, "big")
    encoded = ""

    while number:

        number, remainder = divmod(
            number,
            58,
        )

        encoded = (
            BASE58_ALPHABET[remainder]
            + encoded
        )

    zeroes = (
        len(data)
        - len(data.lstrip(b"\x00"))
    )

    return "1" * zeroes + encoded


def base58_decode(value: str) -> bytes:

    number = 0

    for char in value:

        if char not in BASE58_ALPHABET:
            raise ValueError(
                "invalid Base58 character"
            )

        number = (
            number * 58
            + BASE58_ALPHABET.index(char)
        )

    raw = (
        number.to_bytes(
            (number.bit_length() + 7) // 8,
            "big",
        )
        if number
        else b""
    )

    zeroes = (
        len(value)
        - len(value.lstrip("1"))
    )

    return b"\x00" * zeroes + raw


# ============================================================
# ADDRESS
# ============================================================

def address_checksum(payload: bytes) -> bytes:

    return blake3_256(
        b"CYTHAN|ADDRESS|"
        + payload
    )[:4]


def address_from_pubkey(pubkey: bytes) -> str:

    digest = hashlib.sha256(pubkey).digest()

    ripemd = hashlib.new("ripemd160")
    ripemd.update(digest)

    key_hash = ripemd.digest()

    payload = (
        CYTHAN_ADDRESS_VERSION
        + key_hash
    )

    return base58_encode(
        payload
        + address_checksum(payload)
    )


# ============================================================
# CYX WALLET / HEIGHT-DERIVED KEYPAIR
# ============================================================

SECP256K1_ORDER = int(
    "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141",
    16,
)


def load_or_create_wallet_seed() -> bytes:
    """Load the persistent CYX wallet seed or create it once."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if WALLET_SEED_FILE.exists():
        seed = bytes.fromhex(
            WALLET_SEED_FILE.read_text(encoding="utf-8").strip()
        )
        if len(seed) != 32:
            raise ValueError("invalid CYX wallet seed length")
        return seed

    seed = secrets.token_bytes(32)
    WALLET_SEED_FILE.write_text(seed.hex() + "\n", encoding="utf-8")
    try:
        WALLET_SEED_FILE.chmod(0o600)
    except OSError:
        pass
    return seed


def cyx_height_private_key(
    height: int,
    previous_hash: str,
    wallet_seed: bytes | None = None,
) -> int:
    """Derive a secp256k1 private scalar for a chain height."""
    if height < 0:
        raise ValueError("height must be non-negative")

    seed = wallet_seed if wallet_seed is not None else load_or_create_wallet_seed()
    if len(seed) != 32:
        raise ValueError("wallet seed must be exactly 32 bytes")

    context = canonical({
        "network": NETWORK,
        "ticker": COIN_TICKER,
        "height": height,
        "previous_hash": previous_hash.lower(),
    })

    for counter in range(256):
        material = hmac.new(
            seed,
            b"CYTHAN|CYX|SECP256K1|HEIGHT|" + context + bytes([counter]),
            hashlib.sha256,
        ).digest()
        scalar = int.from_bytes(material, "big") % SECP256K1_ORDER
        if scalar:
            return scalar

    raise RuntimeError("unable to derive a valid CYX private key")


SECP256K1_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
SECP256K1_GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
SECP256K1_GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8


def secp256k1_compressed_pubkey(private_scalar: int) -> bytes:
    """Pure-Python compressed secp256k1 public key derivation."""
    if not (1 <= private_scalar < SECP256K1_ORDER):
        raise ValueError("invalid secp256k1 private scalar")

    p = SECP256K1_P
    point = None
    addend = (SECP256K1_GX, SECP256K1_GY)

    def add(P, Q):
        if P is None:
            return Q
        if Q is None:
            return P
        x1, y1 = P
        x2, y2 = Q
        if x1 == x2:
            if (y1 + y2) % p == 0:
                return None
            m = (3 * x1 * x1) * pow(2 * y1, p - 2, p) % p
        else:
            m = (y2 - y1) * pow(x2 - x1, p - 2, p) % p
        x3 = (m * m - x1 - x2) % p
        y3 = (m * (x1 - x3) - y1) % p
        return x3, y3

    k = private_scalar
    while k:
        if k & 1:
            point = add(point, addend)
        addend = add(addend, addend)
        k >>= 1

    x, y = point
    return bytes([2 + (y & 1)]) + x.to_bytes(32, "big")


def cyx_height_keypair(
    height: int,
    previous_hash: str,
    wallet_seed: bytes | None = None,
) -> dict[str, str]:
    """Return private key, compressed public key, and CYX address."""
    private_key = cyx_height_private_key(
        height,
        previous_hash,
        wallet_seed,
    )

    private_bytes = private_key.to_bytes(32, "big")
    public_key = secp256k1_compressed_pubkey(private_key)

    return {
        "height": str(height),
        "private_key": private_bytes.hex(),
        "public_key": public_key.hex(),
        "address": address_from_pubkey(public_key),
    }


def validate_address(address: str) -> bool:

    try:

        raw = base58_decode(address)

        if len(raw) != 25:
            return False

        payload = raw[:-4]
        checksum = raw[-4:]

        if payload[:1] != CYTHAN_ADDRESS_VERSION:
            return False

        return checksum == address_checksum(payload)

    except Exception:

        return False


# ============================================================
# TRANSACTIONS
# ============================================================

def transaction_id(transaction: dict) -> str:

    body = dict(transaction)
    body.pop("txid", None)

    return double_sha256(
        canonical(body)
    ).hex()


def make_transaction(
    sender: str,
    recipient: str,
    amount: int,
) -> dict:

    if amount <= 0:
        raise ValueError(
            "amount must be positive"
        )

    if not validate_address(recipient):
        raise ValueError(
            "invalid recipient address"
        )

    tx = {
        "sender": sender,
        "recipient": recipient,
        "amount": amount,
        "timestamp": time.time(),
    }

    tx["txid"] = transaction_id(tx)

    return tx


# ============================================================
# BLOCK
# ============================================================

@dataclass
class Block:

    height: int
    timestamp: int
    previous_hash: str
    transactions: list
    target: str
    cythan_commitment: str
    joatt_state: str
    joatt_identifier: str
    cythanx_organism: str = ""
    nonce: int = 0
    hash: str = ""

    def header(self) -> dict:

        return {
            "height": self.height,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
            "transactions": self.transactions,
            "target": self.target,
            "cythan_commitment":
                self.cythan_commitment,
            "joatt_state":
                self.joatt_state,
            "joatt_identifier":
                self.joatt_identifier,
            "cythanx_organism":
                self.cythanx_organism,
            "nonce": self.nonce,
        }

    def hash_bytes(self) -> bytes:

        header = canonical(self.header())

        return scrypt256(
            header,
            salt=header,
        )

    def calculate_hash(self) -> str:
        return self.hash_bytes().hex()

    def calculate_legacy_hash(self) -> str:
        """Hash format used before the CYTHANX organism field was added."""
        header = {
            "height": self.height,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
            "transactions": self.transactions,
            "target": self.target,
            "cythan_commitment": self.cythan_commitment,
            "joatt_state": self.joatt_state,
            "joatt_identifier": self.joatt_identifier,
            "nonce": self.nonce,
        }
        raw = canonical(header)
        return scrypt256(raw, salt=raw).hex()

    def mine(self) -> bool:

        targets = build_targets(int(self.target, 16))
        network_target = targets["network"]
        controller_target = targets["controller"]

        # Runtime JOATT state is mutated on every second hash attempt.
        # The block header remains canonical; the mutation feeds the mining
        # controller/yield path without silently rewriting consensus fields.
        runtime_joatt = bytes.fromhex(self.joatt_state)
        hash_attempts = 0
        last_mutation = None

        while RUNNING:

            hash_attempts += 1
            header = self.header()

            organism = cythanx_organism_state(
                self.height,
                self.previous_hash,
                self.transactions,
                self.nonce,
            )

            ok, controller_digest = minotaurx_meets_target(
                organism,
                header,
                self.nonce,
                controller_target,
            )

            # CYX/CYTHAN consensus is always evaluated with its canonical
            # Scrypt hash.  JOATT is an auxiliary state/yield lineage layer.
            digest = self.hash_bytes()

            # On every other CYX hash attempt, mutate JOATT and derive a
            # deterministic BTC-yield identifier.  This identifier is NOT
            # itself BTC; real BTC can only come from an accepted Bitcoin
            # SHA-256d Stratum share.
            if hash_attempts % JOATT_MUTATION_INTERVAL == 0:
                last_mutation = mutate_joatt(
                    runtime_joatt,
                    hash_attempts,
                    digest,
                )
                runtime_joatt = bytes.fromhex(
                    last_mutation["state256"]
                )
                yield_id = bitcoin_yield_digest(
                    last_mutation,
                    digest,
                )
                print(
                    f"[JOATT MUTATE] hash={hash_attempts} "
                    f"id={last_mutation['identifier64']} "
                    f"BTC-yield={yield_id}"
                )

            # MinotaurX remains the controller/selection layer, while the
            # CYTHAN Scrypt target remains authoritative for block validity.
            if ok and target_meets(digest, network_target):
                self.hash = digest.hex()
                return True

            self.nonce += 1

        return False


# ============================================================
# BLOCKCHAIN
# ============================================================

class CythanMainnet:

    def __init__(self, strict: bool = True):

        DATA_DIR.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.chain: list[Block] = []
        self.pending: list[dict] = []

        if CHAIN_FILE.exists():

            self.load()

            # Repair only representational hash drift caused by the transition
            # between legacy and organism-aware headers. This never changes a
            # block header, transactions, target, nonce, or consensus data; it
            # only selects the already-valid stored hash representation required
            # for exact previous_hash linkage.
            repaired = self.repair_chain_hash_links()
            if repaired:
                self.save()
                print(f"[CHAIN] repaired {repaired} hash link(s)")

            diagnostic = self.validate_diagnostic()
            if not diagnostic["ok"]:
                if strict:
                    raise RuntimeError(self.validation_report())
                print("[CHAIN] loaded with validation failure")
                print(self.validation_report())
            else:
                print("[CHAIN] loaded")

        else:

            self.create_genesis()

    @property
    def latest(self) -> Block:
        return self.chain[-1]

    def current_target(self) -> int:

        if len(self.chain) <= 1:
            return INITIAL_TARGET

        if (
            len(self.chain) - 1
            < DIFFICULTY_WINDOW
        ):
            return int(
                self.latest.target,
                16,
            )

        window = self.chain[
            -DIFFICULTY_WINDOW:
        ]

        actual = max(
            1,
            window[-1].timestamp
            - window[0].timestamp,
        )

        expected = (
            TARGET_BLOCK_TIME
            * (DIFFICULTY_WINDOW - 1)
        )

        ratio = actual / expected

        ratio = max(
            0.25,
            min(4.0, ratio),
        )

        old_target = int(
            self.latest.target,
            16,
        )

        new_target = int(
            old_target * ratio
        )

        return max(
            1,
            min(
                MAX_TARGET,
                new_target,
            ),
        )

    def block_reward(self, height: int) -> int:

        halvings = (
            height // HALVING_INTERVAL
        )

        if halvings >= 63:
            return 0

        reward = INITIAL_REWARD >> halvings
        issued = sum(
            tx.get("amount", 0)
            for block in self.chain
            for tx in block.transactions
            if tx.get("type") == "MINING_REWARD"
        )
        return max(0, min(reward, COIN_MAX_SUPPLY - issued))

    # --------------------------------------------------------
    # GENESIS
    # --------------------------------------------------------

    def create_genesis(self):

        payload = canonical({
            "network": NETWORK,
            "version": VERSION,
            "chain_id": CHAIN_ID,
            "message": COIN_GENESIS_MESSAGE,
            "timestamp": 0,
            "supply": 0,
            "consensus": CONSENSUS_POW,
        })

        cythan = cythanize(payload)

        transformed = transmogrify(
            payload,
            bytes.fromhex(
                cythan["commitment"]
            ),
        )

        state = joatt(
            canonical(transformed)
        )

        block = Block(
            height=0,
            timestamp=0,
            previous_hash="00" * 32,
            transactions=[{
                "type": "GENESIS",
                "network": NETWORK,
                "chain_id": CHAIN_ID,
                "message":
                    "CYTHAN MAINNET GENESIS",
            }],
            target=f"{INITIAL_TARGET:064x}",
            cythan_commitment=(
                transformed["final"]["commitment"]
            ),
            joatt_state=state["state256"],
            joatt_identifier=state["identifier64"],
            cythanx_organism=cythanx_organism_hash({
                "height": 0,
                "previous_hash": "00" * 32,
                "transactions": [{
                    "type": "GENESIS",
                    "network": NETWORK,
                    "chain_id": CHAIN_ID,
                    "message": COIN_GENESIS_MESSAGE,
                }],
            }),
        )

        block.hash = block.calculate_hash()

        self.chain = [block]

        self.save()
        self.save_state(state)

        print("[GENESIS]", block.hash)

    # --------------------------------------------------------
    # BALANCE
    # --------------------------------------------------------

    def balance(self, address: str) -> int:

        total = 0

        for block in self.chain:

            for tx in block.transactions:

                if tx.get("type") == "MINING_REWARD":

                    if tx.get("recipient") == address:
                        total += tx["amount"]

                    continue

                if tx.get("sender") == address:
                    total -= tx["amount"]

                if tx.get("recipient") == address:
                    total += tx["amount"]

        return total

    # --------------------------------------------------------
    # TRANSACTION VALIDATION
    # --------------------------------------------------------

    def validate_transactions(
        self,
        transactions: list,
        height: int,
    ) -> bool:

        reward_count = 0

        for tx in transactions:

            if tx.get("type") == "MINING_REWARD":

                reward_count += 1

                if reward_count > 1:
                    return False

                if tx.get("sender") != NETWORK:
                    return False

                if tx.get("amount") != (
                    self.block_reward(height)
                ):
                    return False

                continue

            sender = tx.get("sender")
            recipient = tx.get("recipient")
            amount = tx.get("amount")

            if not isinstance(sender, str):
                return False

            if not isinstance(recipient, str):
                return False

            if not validate_address(recipient):
                return False

            if not isinstance(amount, int):
                return False

            if amount <= 0:
                return False

        return True

    # --------------------------------------------------------
    # STATE
    # --------------------------------------------------------

    def build_state(self, transactions):

        previous_commitment = bytes.fromhex(
            self.latest.cythan_commitment
        )

        previous_state = bytes.fromhex(
            self.latest.joatt_state
        )

        payload = canonical({
            "height": len(self.chain),
            "previous_hash": self.latest.hash,
            "transactions": transactions,
            "network": NETWORK,
            "chain_id": CHAIN_ID,
        })

        first = cythanize(
            payload,
            previous_commitment,
        )

        transformed = transmogrify(
            payload,
            bytes.fromhex(
                first["commitment"]
            ),
        )

        state_payload = canonical({
            "transformed": transformed,
            "previous_hash": self.latest.hash,
            "height": len(self.chain),
        })

        state = joatt(
            state_payload,
            previous_state,
        )

        return transformed["final"], state

    # --------------------------------------------------------
    # MINING
    # --------------------------------------------------------

    def mine_block(self) -> bool:

        height = len(self.chain)

        reward = self.block_reward(height)

        transactions = list(self.pending)

        transactions.append({
            "type": "MINING_REWARD",
            "sender": NETWORK,
            "recipient": MINER_ADDRESS,
            "amount": reward,
            "timestamp": int(time.time()),
        })

        if not self.validate_transactions(
            transactions,
            height,
        ):
            raise RuntimeError(
                "invalid transaction set"
            )

        cythan, state = self.build_state(
            transactions
        )

        target = self.current_target()

        organism_commitment = cythanx_organism_hash({
            "height": height,
            "previous_hash": self.latest.hash,
            "transactions": transactions,
        })

        block = Block(
            height=height,
            timestamp=int(time.time()),
            previous_hash=self.latest.hash,
            transactions=transactions,
            target=f"{target:064x}",
            cythan_commitment=cythan["commitment"],
            joatt_state=state["state256"],
            joatt_identifier=state["identifier64"],
            cythanx_organism=organism_commitment,
        )

        print(
            f"[MINING] height={height} "
            f"target={block.target}"
        )

        started = time.monotonic()

        if not block.mine():
            return False

        elapsed = (
            time.monotonic()
            - started
        )

        self.chain.append(block)
        self.pending.clear()

        self.save()
        self.save_state(state)

        print(
            f"[BLOCK] {block.height} "
            f"nonce={block.nonce} "
            f"time={elapsed:.3f}s"
        )

        print("[HASH]", block.hash)

        return True

    # --------------------------------------------------------
    # VALIDATION
    # --------------------------------------------------------

    def repair_chain_hash_links(self) -> int:
        """Normalize stored hash representations so every link matches exactly.

        A persisted block may have a valid current-header hash or a valid legacy
        hash. When an older child block explicitly references one of those valid
        representations, select that representation for the preceding block.
        The method refuses to invent hashes or alter block headers.
        """
        if not self.chain:
            return 0

        candidates: list[set[str]] = []
        for block in self.chain:
            current = block.calculate_hash()
            legacy = block.calculate_legacy_hash()
            valid = {current, legacy}
            if block.hash not in valid:
                # Header itself is corrupted; do not attempt a destructive repair.
                return 0
            candidates.append(valid)

        selected = [block.hash for block in self.chain]

        # A child's previous_hash is authoritative evidence of which valid hash
        # representation the parent must expose.
        for index in range(len(self.chain) - 1):
            child_link = self.chain[index + 1].previous_hash
            if child_link in candidates[index]:
                selected[index] = child_link

        # Verify all exact links can now be satisfied without changing headers.
        if self.chain[0].previous_hash != "00" * 32:
            return 0
        for index in range(1, len(self.chain)):
            if self.chain[index].previous_hash != selected[index - 1]:
                return 0

        repaired = 0
        for index, block in enumerate(self.chain):
            if block.hash != selected[index]:
                block.hash = selected[index]
                repaired += 1
        return repaired

    def validate_diagnostic(self) -> dict[str, Any]:
        """Validate the chain and return the exact block/field on failure."""
        def fail(block_index, field, reason, expected=None, actual=None, **extra):
            result = {
                "ok": False,
                "block": block_index,
                "field": field,
                "reason": reason,
            }
            if expected is not None:
                result["expected"] = expected
            if actual is not None:
                result["actual"] = actual
            result.update(extra)
            return result

        if not self.chain:
            return fail(None, "chain", "chain is empty")

        genesis = self.chain[0]
        if genesis.height != 0:
            return fail(0, "height", "genesis height must be 0",
                        expected=0, actual=genesis.height)

        expected_previous = "00" * 32
        if genesis.previous_hash != expected_previous:
            return fail(0, "previous_hash", "invalid genesis previous hash",
                        expected=expected_previous, actual=genesis.previous_hash)

        current_hash = genesis.calculate_hash()
        legacy_hash = genesis.calculate_legacy_hash()
        if genesis.hash not in (current_hash, legacy_hash):
            return fail(
                0, "hash", "genesis hash does not match current or legacy header",
                expected={"current": current_hash, "legacy": legacy_hash},
                actual=genesis.hash,
            )

        for index in range(1, len(self.chain)):
            current = self.chain[index]
            previous = self.chain[index - 1]

            if current.height != index:
                return fail(index, "height", "height does not match chain index",
                            expected=index, actual=current.height)

            # Validate this block's own hash before using it as a link target.
            # This prevents a corrupted previous block from being misreported as
            # only a previous_hash failure in the following block.
            calculated_hash = current.calculate_hash()
            legacy_hash = current.calculate_legacy_hash()
            if current.hash not in (calculated_hash, legacy_hash):
                return fail(
                    index, "hash", "stored hash does not match block header",
                    expected={"current": calculated_hash, "legacy": legacy_hash},
                    actual=current.hash,
                )

            # Chain-link invariant: every block must contain the exact stored
            # hash of the immediately preceding validated block.
            expected_previous_hash = previous.hash
            if current.previous_hash != expected_previous_hash:
                return fail(
                    index,
                    "previous_hash",
                    "does not exactly match previous block hash",
                    expected=expected_previous_hash,
                    actual=current.previous_hash,
                    previous_block=index - 1,
                    previous_block_hash=previous.hash,
                )

            if current.cythanx_organism:
                expected_organism = cythanx_organism_hash({
                    "height": current.height,
                    "previous_hash": current.previous_hash,
                    "transactions": current.transactions,
                })
                if current.cythanx_organism != expected_organism:
                    return fail(index, "cythanx_organism",
                                "organism commitment mismatch",
                                expected=expected_organism,
                                actual=current.cythanx_organism)

            try:
                hash_value = int(current.hash, 16)
            except (TypeError, ValueError):
                return fail(index, "hash", "hash is not valid hexadecimal",
                            actual=current.hash)

            try:
                target_value = int(current.target, 16)
            except (TypeError, ValueError):
                return fail(index, "target", "target is not valid hexadecimal",
                            actual=current.target)

            if hash_value > target_value:
                return fail(index, "hash", "proof of work does not meet target",
                            expected=f"<= {current.target}", actual=current.hash)

            # Transaction diagnostics with exact transaction and field.
            reward_count = 0
            expected_reward = self.block_reward(current.height)
            for tx_index, tx in enumerate(current.transactions):
                if not isinstance(tx, dict):
                    return fail(index, f"transactions[{tx_index}]",
                                "transaction is not an object", actual=repr(tx))

                if tx.get("type") == "MINING_REWARD":
                    reward_count += 1
                    if reward_count > 1:
                        return fail(index, f"transactions[{tx_index}].type",
                                    "more than one mining reward transaction",
                                    expected="at most one", actual=reward_count)
                    if tx.get("sender") != NETWORK:
                        return fail(index, f"transactions[{tx_index}].sender",
                                    "invalid mining reward sender",
                                    expected=NETWORK, actual=tx.get("sender"))
                    if tx.get("amount") != expected_reward:
                        return fail(index, f"transactions[{tx_index}].amount",
                                    "invalid mining reward amount",
                                    expected=expected_reward, actual=tx.get("amount"))
                    continue

                for field in ("sender", "recipient", "amount"):
                    if field not in tx:
                        return fail(index, f"transactions[{tx_index}].{field}",
                                    "required field missing")

                if not isinstance(tx.get("sender"), str):
                    return fail(index, f"transactions[{tx_index}].sender",
                                "sender must be a string", actual=tx.get("sender"))
                if not isinstance(tx.get("recipient"), str):
                    return fail(index, f"transactions[{tx_index}].recipient",
                                "recipient must be a string", actual=tx.get("recipient"))
                if not validate_address(tx["recipient"]):
                    return fail(index, f"transactions[{tx_index}].recipient",
                                "invalid recipient address", actual=tx["recipient"])
                if not isinstance(tx.get("amount"), int):
                    return fail(index, f"transactions[{tx_index}].amount",
                                "amount must be an integer", actual=tx.get("amount"))
                if tx["amount"] <= 0:
                    return fail(index, f"transactions[{tx_index}].amount",
                                "amount must be positive", expected="> 0",
                                actual=tx["amount"])

        return {"ok": True, "height": len(self.chain) - 1}

    def validate(self) -> bool:
        """Backward-compatible boolean validation."""
        return bool(self.validate_diagnostic()["ok"])

    def validation_report(self) -> str:
        """Return a compact human-readable validation report."""
        result = self.validate_diagnostic()
        if result["ok"]:
            return f"CHAIN VALID: height={result['height']}"

        parts = [
            "CHAIN VALIDATION FAILED",
            f"block={result['block']}",
            f"field={result['field']}",
            f"reason={result['reason']}",
        ]
        if "expected" in result:
            parts.append(f"expected={result['expected']}")
        if "actual" in result:
            parts.append(f"actual={result['actual']}")
        if "previous_block" in result:
            parts.append(f"previous_block={result['previous_block']}")
        return " | ".join(parts)

    # --------------------------------------------------------
    # STORAGE
    # --------------------------------------------------------

    def save(self):

        data = {
            "network": NETWORK,
            "version": VERSION,
            "chain_id": CHAIN_ID,
            "protocol": P2P_PROTOCOL,
            "chain": [
                asdict(block)
                for block in self.chain
            ],
        }

        temporary = CHAIN_FILE.with_suffix(".tmp")

        temporary.write_text(
            json.dumps(data, indent=2),
            encoding="utf-8",
        )

        temporary.replace(CHAIN_FILE)

    def save_state(self, state):

        data = {
            "network": NETWORK,
            "chain_id": CHAIN_ID,
            "timestamp": time.time(),
            "state": state,
        }

        temporary = STATE_FILE.with_suffix(".tmp")

        temporary.write_text(
            json.dumps(data, indent=2),
            encoding="utf-8",
        )

        temporary.replace(STATE_FILE)

    def load(self):

        data = json.loads(
            CHAIN_FILE.read_text(
                encoding="utf-8"
            )
        )

        if data.get("network") != NETWORK:
            raise RuntimeError(
                "network mismatch"
            )

        if data.get("chain_id") != CHAIN_ID:
            raise RuntimeError(
                "chain ID mismatch"
            )

        self.chain = []
        for raw_block in data["chain"]:
            # Backward compatibility with pre-organism CYTHAN chain files.
            raw_block.setdefault("cythanx_organism", "")
            self.chain.append(Block(**raw_block))


# ============================================================
# CYTHANX MIRACLE ENGINE
# ============================================================

def miracle_digest(height, organism_state, share_hash, worker, nonce):
    payload = canonical({
        "version": MIRACLE_VERSION,
        "height": height,
        "organism": organism_state,
        "share": share_hash,
        "worker": worker,
        "nonce": nonce,
    })
    return double_sha256(MIRACLE_DOMAIN + payload)


def leading_zero_bits(digest):
    count = 0
    for byte in digest:
        if byte == 0:
            count += 8
        else:
            count += 8 - byte.bit_length()
            break
    return count


def load_miracles():
    if not MIRACLE_STATE_FILE.exists():
        return {"version": MIRACLE_VERSION, "events": []}
    try:
        return json.loads(MIRACLE_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"version": MIRACLE_VERSION, "events": []}


def save_miracles(state):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = MIRACLE_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(MIRACLE_STATE_FILE)


def evaluate_miracle(height, organism_state, share_hash, worker, nonce):
    digest = miracle_digest(
        height, organism_state, share_hash, worker, nonce
    )
    zeros = leading_zero_bits(digest)

    if zeros < MIRACLE_DIFFICULTY:
        return None

    event = {
        "version": MIRACLE_VERSION,
        "height": height,
        "worker": worker,
        "nonce": nonce,
        "digest": digest.hex(),
        "leading_zero_bits": zeros,
        "organism": organism_state,
        "timestamp": int(time.time()),
    }

    state = load_miracles()
    state.setdefault("events", []).append(event)
    save_miracles(state)

    print(
        f"[MIRACLE] height={height} worker={worker} "
        f"zeros={zeros} digest={digest.hex()}"
    )
    return event


# ============================================================
# LOCAL INTERNAL SHARE POOL
# ============================================================

def share_target(network_target: int) -> int:
    """Backward-compatible accessor for the canonical share target."""
    return build_targets(network_target)["share"]


def load_shares() -> dict:
    if not SHARE_STATE_FILE.exists():
        return {"workers": {}, "shares": 0, "accepted": 0, "rejected": 0}

    try:
        return json.loads(SHARE_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"workers": {}, "shares": 0, "accepted": 0, "rejected": 0}


def save_shares(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SHARE_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(state, indent=2),
        encoding="utf-8",
    )
    tmp.replace(SHARE_STATE_FILE)


def internal_share_job(chain: CythanMainnet) -> dict:
    latest = chain.latest
    target = chain.current_target()
    targets = build_targets(target)
    return {
        "ok": True,
        "network": NETWORK,
        "job": {
            "height": len(chain.chain),
            "previous_hash": latest.hash,
            # Legacy fields retained for compatibility.
            "target": f"{targets['network']:064x}",
            "share_target": f"{targets['share']:064x}",
            # Canonical multi-target set.
            "targets": {
                "network": f"{targets['network']:064x}",
                "share": f"{targets['share']:064x}",
                "controller": f"{targets['controller']:064x}",
                "milestone": f"{targets['milestone']:064x}",
            },
            "milestone_bits": MIRACLE_DIFFICULTY,
            "algorithm": MINING_CONTROLLER,
            "consensus": CONSENSUS_POW,
        },
    }


def accept_internal_share(
    chain: CythanMainnet,
    request: dict,
) -> dict:
    worker = request.get("worker")
    nonce = request.get("nonce")

    if not isinstance(worker, str) or not worker:
        return {"ok": False, "error": "invalid worker"}

    if not isinstance(nonce, int) or nonce < 0 or nonce > 0xffffffff:
        return {"ok": False, "error": "nonce must be uint32"}

    state = load_shares()
    state.setdefault("workers", {})
    state.setdefault("shares", 0)
    state.setdefault("accepted", 0)
    state.setdefault("rejected", 0)

    target = chain.current_target()
    targets = build_targets(target)
    job = internal_share_job(chain)["job"]

    organism = cythanx_organism_state(
        job["height"],
        job["previous_hash"],
        chain.pending,
        0,
    )

    header = {
        "height": job["height"],
        "previous_hash": job["previous_hash"],
        "target": job["target"],
        "transactions": chain.pending,
        "cythanx_organism": cythanx_organism_hash({
            "height": job["height"],
            "previous_hash": job["previous_hash"],
            "transactions": chain.pending,
        }),
    }

    digest = minotaurx_controller(
        organism,
        header,
        nonce,
    )

    accepted = target_meets(digest, targets["share"])

    state["workers"].setdefault(worker, {
        "accepted": 0,
        "rejected": 0,
        "last_nonce": None,
    })

    if accepted:
        state["accepted"] += 1
        state["shares"] += 1
        state["workers"][worker]["accepted"] += 1
        state["workers"][worker]["last_nonce"] = nonce
        save_shares(state)

        miracle = evaluate_miracle(
            job["height"],
            organism["state"],
            digest.hex(),
            worker,
            nonce,
        )

        # Mutate JOATT for the accepted-share path as well, then feed that
        # state into Octopus before requesting the BTC payout destination.
        joatt_mutation = mutate_joatt(
            bytes.fromhex(organism["state"]),
            state["accepted"],
            digest,
        )

        octopus = invoke_octopus_on_accepted_share(
            job["height"],
            nonce,
            digest,
            joatt_mutation,
        )

        block_candidate = target_meets(
            digest,
            targets["network"],
        )

        return {
            "ok": True,
            "accepted": True,
            "worker": worker,
            "hash": digest.hex(),
            "block_candidate": block_candidate,
            "miracle": miracle,
            "height": job["height"],
            "joatt_mutation": joatt_mutation,
            "bitcoin_yield_identifier": bitcoin_yield_digest(
                joatt_mutation,
                digest,
            ),
            "btc_real_sats": 0,
            "btc_real_sats_source": "Bitcoin Stratum pool accepted shares; pool payout required",
            "octopus": octopus,
        }

    state["rejected"] += 1
    state["workers"][worker]["rejected"] += 1
    save_shares(state)

    return {
        "ok": True,
        "accepted": False,
        "worker": worker,
        "hash": digest.hex(),
        "height": job["height"],
    }


async def handle_share_peer(reader, writer, chain: CythanMainnet):
    peer = writer.get_extra_info("peername")
    try:
        while RUNNING:
            line = await reader.readline()
            if not line:
                break

            try:
                request = json.loads(line.decode())
            except Exception:
                await send_json(writer, {
                    "ok": False,
                    "error": "invalid JSON",
                })
                continue

            command = str(request.get("command", "")).upper()

            if command == "GET_JOB":
                await send_json(
                    writer,
                    internal_share_job(chain),
                )

            elif command == "SUBMIT_SHARE":
                await send_json(
                    writer,
                    accept_internal_share(chain, request),
                )

            elif command == "SHARE_STATUS":
                await send_json(
                    writer,
                    {
                        "ok": True,
                        "state": load_shares(),
                    },
                )

            elif command == "MIRACLE_STATUS":
                await send_json(
                    writer,
                    {
                        "ok": True,
                        "state": load_miracles(),
                        "difficulty_bits": MIRACLE_DIFFICULTY,
                    },
                )

            else:
                await send_json(writer, {
                    "ok": False,
                    "error": "unknown share command",
                })

    except (
        ConnectionResetError,
        BrokenPipeError,
        asyncio.IncompleteReadError,
    ):
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


# ============================================================
# JSON NETWORK PROTOCOL
# ============================================================

async def send_json(writer, data):

    writer.write(
        (
            json.dumps(
                data,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()
    )

    await writer.drain()


async def handle_peer(
    reader,
    writer,
    chain: CythanMainnet,
    control: bool = False,
):

    peer = writer.get_extra_info("peername")

    print(
        f"[{'CONTROL' if control else 'P2P'}] "
        f"connected {peer}"
    )

    try:

        while RUNNING:

            line = await reader.readline()

            if not line:
                break

            try:
                request = json.loads(
                    line.decode()
                )

            except Exception:

                await send_json(
                    writer,
                    {
                        "ok": False,
                        "error": "invalid JSON",
                    },
                )

                continue

            command = str(
                request.get(
                    "command",
                    "",
                )
            ).upper()

            if command == "PING":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "response": "PONG",
                        "network": NETWORK,
                    },
                )

            elif command == "COIN_INFO":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "name": COIN_NAME,
                        "ticker": COIN_TICKER,
                        "unit": COIN_UNIT,
                        "decimals": COIN_DECIMALS,
                        "max_supply": COIN_MAX_SUPPLY,
                        "network": NETWORK,
                        "chain_id": CHAIN_ID,
                        "consensus": CONSENSUS_POW,
                        "controller": MINING_CONTROLLER,
                    },
                )

            elif command == "STATUS":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "network": NETWORK,
                        "version": VERSION,
                        "chain_id": CHAIN_ID,
                        "protocol": P2P_PROTOCOL,
                        "height":
                            len(chain.chain) - 1,
                        "target":
                            f"{chain.current_target():064x}",
                        "targets": {
                            name: f"{value:064x}"
                            for name, value in
                            build_targets(chain.current_target()).items()
                        },
                        "milestone_bits": MIRACLE_DIFFICULTY,
                        "reward":
                            chain.block_reward(
                                len(chain.chain)
                            ),
                        "block_time":
                            TARGET_BLOCK_TIME,
                        "pow": CONSENSUS_POW,
                        "controller": MINING_CONTROLLER,
                        "mode": NETWORK_MODE,
                        "shares": load_shares(),
                    },
                )

            elif command == "GET_BLOCK":

                height = request.get("height")

                if not isinstance(height, int):

                    await send_json(
                        writer,
                        {
                            "ok": False,
                            "error":
                                "invalid height",
                        },
                    )

                    continue

                if not (
                    0 <= height < len(chain.chain)
                ):

                    await send_json(
                        writer,
                        {
                            "ok": False,
                            "error":
                                "block not found",
                        },
                    )

                    continue

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "block":
                            asdict(
                                chain.chain[height]
                            ),
                    },
                )

            elif command == "GET_CHAIN":

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "height":
                            len(chain.chain) - 1,
                        "chain": [
                            asdict(block)
                            for block in chain.chain
                        ],
                    },
                )

            elif command == "BALANCE":

                address = request.get("address")

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "address": address,
                        "balance":
                            chain.balance(address)
                            if isinstance(
                                address,
                                str,
                            )
                            else 0,
                    },
                )

            elif command == "ORGANISM":

                latest = chain.latest
                await send_json(
                    writer,
                    {
                        "ok": True,
                        "organism": cythanx_organism_payload(latest),
                        "commitment": latest.cythanx_organism,
                        "height": latest.height,
                    },
                )

            elif command == "VALIDATE_ADDRESS":

                address = request.get("address")

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "valid":
                            isinstance(
                                address,
                                str,
                            )
                            and validate_address(
                                address
                            ),
                    },
                )

            elif command == "STOP":

                # Never allow public P2P peers
                # to shut down the node.
                if not control:

                    await send_json(
                        writer,
                        {
                            "ok": False,
                            "error":
                                "STOP requires local control",
                        },
                    )

                    continue

                await send_json(
                    writer,
                    {
                        "ok": True,
                        "response": "SHUTDOWN",
                    },
                )

                shutdown_network()

            else:

                await send_json(
                    writer,
                    {
                        "ok": False,
                        "error":
                            "unknown command",
                    },
                )

    except (
        ConnectionResetError,
        BrokenPipeError,
        asyncio.IncompleteReadError,
    ):
        pass

    finally:

        writer.close()

        try:
            await writer.wait_closed()
        except Exception:
            pass

        print(
            f"[{'CONTROL' if control else 'P2P'}] "
            f"disconnected {peer}"
        )


# ============================================================
# NETWORK SERVERS
# ============================================================

async def network_servers(
    chain: CythanMainnet,
):

    p2p_server = await asyncio.start_server(
        lambda reader, writer:
            handle_peer(
                reader,
                writer,
                chain,
                False,
            ),
        P2P_HOST,
        P2P_PORT,
    )

    control_server = await asyncio.start_server(
        lambda reader, writer:
            handle_peer(
                reader,
                writer,
                chain,
                True,
            ),
        CONTROL_HOST,
        CONTROL_PORT,
    )

    share_server = await asyncio.start_server(
        lambda reader, writer:
            handle_share_peer(
                reader,
                writer,
                chain,
            ),
        SHARE_HOST,
        SHARE_PORT,
    )

    print(
        f"[P2P]     listening "
        f"{P2P_HOST}:{P2P_PORT}"
    )

    print(
        f"[CONTROL] listening "
        f"{CONTROL_HOST}:{CONTROL_PORT}"
    )

    print(
        f"[SHARES]  listening "
        f"{SHARE_HOST}:{SHARE_PORT}"
    )

    async with (
        p2p_server,
        control_server,
        share_server,
    ):

        await asyncio.gather(
            p2p_server.serve_forever(),
            control_server.serve_forever(),
            share_server.serve_forever(),
        )


def start_network(chain):

    try:

        asyncio.run(
            network_servers(chain)
        )

    except OSError as error:

        print(
            "[NETWORK ERROR]",
            error,
        )


# ============================================================
# SHUTDOWN
# ============================================================

def shutdown_network():

    global RUNNING

    if RUNNING:
        print("\n[SHUTDOWN] requested")

    RUNNING = False


def signal_handler(signum, frame):

    shutdown_network()


signal.signal(
    signal.SIGINT,
    signal_handler,
)

signal.signal(
    signal.SIGTERM,
    signal_handler,
)


# ============================================================
# AUTOMATED MINING
# ============================================================

def wait_until_next_block(
    block_start: float,
):

    deadline = (
        block_start
        + BLOCK_INTERVAL
    )

    while RUNNING:

        remaining = (
            deadline
            - time.monotonic()
        )

        if remaining <= 0:
            return

        time.sleep(
            min(1.0, remaining)
        )


def run_mainnet_automation(
    retry_delay: float = 5.0,
    max_retries: int | None = None,
):
    """Run CYTHANX mainnet automation with recoverable retries."""
    global RUNNING

    retries = 0
    while RUNNING:
        try:
            print("[AUTOMATION] CYTHANX mainnet automation starting")
            automate()
            return
        except KeyboardInterrupt:
            shutdown_network()
            return
        except Exception as error:
            retries += 1
            print(f"[AUTOMATION ERROR] {error}")

            if max_retries is not None and retries >= max_retries:
                print("[AUTOMATION] retry limit reached")
                shutdown_network()
                raise

            if not RUNNING:
                return

            print(
                f"[AUTOMATION] retry {retries}; "
                f"waiting {retry_delay:.1f}s"
            )
            time.sleep(retry_delay)


def automate():

    if NETWORK_MODE != "MAINNET":
        raise RuntimeError("mainnet configuration is disabled")

    if CONSENSUS_POW != "SCRYPT":
        raise RuntimeError("unsupported consensus configuration")

    chain = CythanMainnet()

    network_thread = threading.Thread(
        target=start_network,
        args=(chain,),
        daemon=True,
        name="cythan-network",
    )

    network_thread.start()

    vector = cythan_vector()

    print()
    print("=" * 72)
    print("                    CYTHANX COIN MAINNET")
    print("=" * 72)

    print(f"Coin          : {COIN_NAME} ({COIN_TICKER})")
    print(f"Unit          : {COIN_UNIT}")
    print(f"Decimals      : {COIN_DECIMALS}")
    print(f"Max supply    : {COIN_MAX_SUPPLY}")
    print(f"Network       : {NETWORK}")
    print(f"Version       : {VERSION}")
    print(f"Chain ID      : {CHAIN_ID}")
    print(f"Protocol      : {P2P_PROTOCOL}")
    print(f"PoW           : {CONSENSUS_POW}")
    print(f"Controller    : {MINING_CONTROLLER}")
    print(f"Mode          : {NETWORK_MODE}")
    print(f"Organism      : {CYTHANX_ORGANISM_NETWORK}")
    print(f"Organism ver. : {CYTHANX_ORGANISM_VERSION}")

    print(
        f"Scrypt        : "
        f"N={SCRYPT_N} "
        f"r={SCRYPT_R} "
        f"p={SCRYPT_P}"
    )

    print(
        f"P2P           : "
        f"{P2P_HOST}:{P2P_PORT}"
    )

    print(
        f"Control       : "
        f"{CONTROL_HOST}:{CONTROL_PORT}"
    )

    print(
        f"Shares        : "
        f"{SHARE_HOST}:{SHARE_PORT}"
    )

    print(
        f"Block time    : "
        f"{TARGET_BLOCK_TIME}s"
    )

    print(
        f"Reward        : "
        f"{INITIAL_REWARD}"
    )

    print(
        f"Halving       : "
        f"{HALVING_INTERVAL}"
    )

    print(
        f"Data          : "
        f"{DATA_DIR}"
    )

    print(
        f"JOAAT         : "
        f"{vector['joaat']:08x}"
    )

    print("=" * 72)

    # --------------------------------------------------------
    # AUTOMATIC BLOCK LOOP
    # --------------------------------------------------------

    while RUNNING:

        try:

            validation = chain.validate_diagnostic()
            if not validation["ok"]:
                raise RuntimeError(chain.validation_report())

            height = (
                len(chain.chain) - 1
            )

            print(
                f"\n[CHAIN] height={height}"
            )

            block_start = time.monotonic()

            success = chain.mine_block()

            if not success:

                if RUNNING:
                    raise RuntimeError(
                        "MINING STOPPED"
                    )

                break

            validation = chain.validate_diagnostic()
            if not validation["ok"]:
                raise RuntimeError(
                    "POST-MINING " + chain.validation_report()
                )

            print(
                f"[VALID] height="
                f"{len(chain.chain) - 1}"
            )

            wait_until_next_block(
                block_start
            )

        except KeyboardInterrupt:

            shutdown_network()
            break

        except Exception as error:

            print(
                "[ERROR]",
                error,
            )

            for _ in range(5):

                if not RUNNING:
                    break

                time.sleep(1)

    # --------------------------------------------------------
    # CLEAN SHUTDOWN
    # --------------------------------------------------------

    try:
        chain.save()
    except Exception as error:
        print(
            "[SAVE ERROR]",
            error,
        )

    print()
    print("=" * 72)
    print("                 CYTHAN MAINNET STOPPED")
    print("=" * 72)
    print(
        f"Final height: "
        f"{len(chain.chain) - 1}"
    )
    print("=" * 72)


# ============================================================
# BTC YIELD + CYTHANX AUTOMATION
# ============================================================

def run_btc_yield_automation(
    url: str = BTC_STRATUM_URL,
    user: str = BTC_STRATUM_USER,
    password: str = BTC_STRATUM_PASSWORD,
    retry_delay: float = 5.0,
):
    """
    Continuous BTC-yield worker.

    CYTHANX automation supplies the work-control state; the Bitcoin miner
    performs canonical SHA-256d Stratum work. Only genuine pool-accepted
    Bitcoin shares are counted as BTC yield. A CYTHANX digest is never
    treated as a Bitcoin payment by itself.
    """
    global RUNNING
    RUNNING = True
    miner = None
    print("[AUTOMATION] BTC yield + CYTHANX automation enabled")
    print("[AUTOMATION] BTC transfer accounting: pool-controlled; local transfer=false")
    print("[AUTOMATION] Only pool-accepted Bitcoin PoW shares qualify for BTC yield")

    while RUNNING:
        try:
            # Keep the local CYTHANX chain/state alive and use its latest
            # organism state as the controller/seed for the mining session.
            chain = CythanMainnet(strict=False)
            latest = chain.latest
            organism = cythanx_organism_payload(latest)
            print(
                f"[CYTHANX] height={latest.height} "
                f"organism={latest.cythanx_organism[:16]}..."
            )

            miner = BitcoinStratumMiner(url, user, password)
            # The existing miner owns the canonical Stratum protocol and
            # Bitcoin header construction. Do not substitute CYTHANX hashes
            # for Bitcoin header hashes.
            miner.run()
            miner.close()
            miner = None

        except KeyboardInterrupt:
            RUNNING = False
            break
        except Exception as error:
            print(f"[BTC AUTOMATION ERROR] {error}")
            if miner is not None:
                try:
                    miner.close()
                except Exception:
                    pass
                miner = None
            if RUNNING:
                time.sleep(max(0.1, retry_delay))

    print("[AUTOMATION] BTC yield worker stopped")

# ============================================================
# JOATT MUTATION + BTC YIELD AUTOMATION
# ============================================================

def run_joatt_btc_yield_automation(
    url: str = BTC_STRATUM_URL,
    user: str = BTC_STRATUM_USER,
    password: str = BTC_STRATUM_PASSWORD,
    retry_delay: float = 5.0,
):
    """
    Unified controller.

    JOATT mutation is performed from the current CYTHANX state and is used
    as controller metadata for the Bitcoin mining session. Bitcoin work
    remains canonical SHA-256d Stratum work. Only pool-accepted Bitcoin
    shares qualify as BTC yield.
    """
    global RUNNING
    RUNNING = True

    print("[AUTOMATION] JOATT mutation + BTC yield enabled")
    print("[AUTOMATION] btc_transfer=false (pool-credit path)")
    print("[AUTOMATION] CYTHANX/JOATT never substitutes for Bitcoin PoW")

    while RUNNING:
        miner = None
        try:
            chain = CythanMainnet(strict=False)
            latest = chain.latest

            organism = cythanx_organism_payload(latest)
            organism_hex = organism.get("state", latest.cythanx_organism)
            if isinstance(organism_hex, str):
                try:
                    state_bytes = bytes.fromhex(organism_hex)
                except ValueError:
                    state_bytes = latest.cythanx_organism.encode()
            else:
                state_bytes = latest.cythanx_organism.encode()

            # Mutate JOATT before starting the BTC session. The resulting
            # state is controller metadata only; it cannot alter Bitcoin
            # consensus/header semantics.
            joatt = mutate_joatt(
                state_bytes,
                latest.height,
                latest.hash.encode(),
            )

            print(
                f"[JOATT] mutation height={latest.height} "
                f"state={joatt if isinstance(joatt, str) else repr(joatt)[:32]}"
            )

            miner = BitcoinStratumMiner(url, user, password)

            # The existing Stratum miner performs the actual Bitcoin work.
            # Keep its job construction/submission untouched so shares sent
            # to the pool are genuine Bitcoin SHA-256d shares.
            miner.run()

        except KeyboardInterrupt:
            RUNNING = False
            break
        except Exception as error:
            print(f"[JOATT/BTC ERROR] {error}")
            if RUNNING:
                time.sleep(max(0.1, retry_delay))
        finally:
            if miner is not None:
                try:
                    miner.close()
                except Exception:
                    pass

    print("[AUTOMATION] JOATT + BTC yield worker stopped")

# ============================================================
# ONE-COMMAND FULL AUTOMATION
# ============================================================

def run_all_automation(
    btc_url: str = BTC_STRATUM_URL,
    btc_user: str = BTC_STRATUM_USER,
    btc_password: str = BTC_STRATUM_PASSWORD,
    retry_delay: float = 5.0,
    enable_btc: bool = True,
) -> None:
    """Run the CYTHANX node/miner and optional BTC Stratum worker together.

    Startup sequence:
      1. Initialize/load the local chain.
      2. Validate the chain and print wallet/status information.
      3. Start the CYTHANX P2P/control/share servers.
      4. Start continuous CYTHANX block mining.
      5. Optionally start the real Bitcoin Stratum SHA-256d worker.

    CYTHANX/JOATT/OCTOPUS remain accounting/controller layers. Only a
    pool-accepted Bitcoin Stratum share can result in BTC pool credit.
    """
    global RUNNING
    RUNNING = True

    if NETWORK_MODE != "MAINNET":
        raise RuntimeError("mainnet configuration is disabled")
    if CONSENSUS_POW != "SCRYPT":
        raise RuntimeError("unsupported consensus configuration")

    # Dependency/preflight check before starting background services.
    if blake3 is None:
        raise RuntimeError("blake3 is required; install with: python -m pip install blake3")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    chain = CythanMainnet(strict=False)
    diagnostic = chain.validate_diagnostic()
    if not diagnostic["ok"]:
        raise RuntimeError(chain.validation_report())

    pair = cyx_height_keypair(len(chain.chain), chain.latest.hash)
    print("\n" + "=" * 72)
    print("                 CYTHANX ONE-COMMAND AUTOMATION")
    print("=" * 72)
    print(f"Network       : {NETWORK}")
    print(f"Chain ID      : {CHAIN_ID}")
    print(f"Height        : {chain.latest.height}")
    print(f"PoW           : {CONSENSUS_POW}")
    print(f"Controller    : {MINING_CONTROLLER}")
    print(f"P2P           : {P2P_HOST}:{P2P_PORT}")
    print(f"Control       : {CONTROL_HOST}:{CONTROL_PORT}")
    print(f"Shares        : {SHARE_HOST}:{SHARE_PORT}")
    print(f"CYX address   : {pair['address']}")
    print(f"BTC worker    : {'enabled' if enable_btc and btc_url and btc_user else 'disabled'}")
    print("=" * 72)

    workers = []

    # CYTHANX node + continuous block mining.
    node_thread = threading.Thread(
        target=run_mainnet_automation,
        kwargs={"retry_delay": retry_delay},
        daemon=True,
        name="cythanx-mainnet",
    )
    node_thread.start()
    workers.append(node_thread)

    # Optional real Bitcoin Stratum worker. It never substitutes CYTHANX
    # hashes for Bitcoin header hashes or creates local BTC transfers.
    if enable_btc and btc_url and btc_user:
        btc_thread = threading.Thread(
            target=run_joatt_btc_yield_automation,
            args=(btc_url, btc_user, btc_password, retry_delay),
            daemon=True,
            name="bitcoin-stratum",
        )
        btc_thread.start()
        workers.append(btc_thread)
    elif enable_btc:
        print("[BTC] disabled: set BTC_STRATUM_URL and BTC_STRATUM_USER to enable it")

    try:
        while RUNNING:
            # Keep the supervisor alive while daemon workers operate.
            time.sleep(1.0)
            if not node_thread.is_alive() and RUNNING:
                print("[SUPERVISOR] CYTHANX worker stopped; shutting down")
                shutdown_network()
    except KeyboardInterrupt:
        shutdown_network()
    finally:
        RUNNING = False
        for worker in workers:
            worker.join(timeout=5.0)
        try:
            CythanMainnet(strict=False).save()
        except Exception as error:
            print(f"[SUPERVISOR] final save error: {error}")
        print("[SUPERVISOR] all automation stopped cleanly")


# ============================================================
# CLI
# ============================================================

def cli_main() -> int:
    parser = argparse.ArgumentParser(prog="cythanx_all_in_one.py", description="CYTHANX experimental coin CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("doctor", "run local dependency/configuration diagnostics"),
        ("init", "initialize/load chain"), ("status", "show chain status"),
        ("validate", "validate with exact diagnostics"), ("repair", "repair compatible hash links"),
        ("mine", "mine one CYTHANX block"), ("automate", "run continuous node/mining"),
        ("wallet", "show next-height public wallet information"),
        ("btc-mine", "mine real Bitcoin SHA-256d Stratum shares; pool pays BTC"),
        ("btc-yield-auto", "continuously run CYTHANX-controlled Bitcoin yield mining"),
        ("joatt-btc-yield-auto", "JOATT mutation + automated Bitcoin yield mining"),
        ("all", "one-command full CYTHANX + JOATT + optional Bitcoin automation"),
    ): sub.add_parser(name, help=help_text)
    btc = sub.choices["btc-mine"]
    auto = sub.choices["btc-yield-auto"]
    joatt_auto = sub.choices["joatt-btc-yield-auto"]
    joatt_auto.add_argument("--url", default=BTC_STRATUM_URL)
    joatt_auto.add_argument("--user", default=BTC_STRATUM_USER)
    joatt_auto.add_argument("--password", default=BTC_STRATUM_PASSWORD)
    joatt_auto.add_argument("--retry-delay", type=float, default=5.0)
    all_cmd = sub.choices["all"]
    all_cmd.add_argument("--url", default=BTC_STRATUM_URL, help="Bitcoin Stratum URL")
    all_cmd.add_argument("--user", default=BTC_STRATUM_USER, help="pool worker/account identifier")
    all_cmd.add_argument("--password", default=BTC_STRATUM_PASSWORD)
    all_cmd.add_argument("--retry-delay", type=float, default=5.0)
    all_cmd.add_argument("--no-btc", action="store_true", help="run CYTHANX automation without Bitcoin Stratum")

    auto.add_argument("--url", default=BTC_STRATUM_URL, help="Bitcoin Stratum URL")
    auto.add_argument("--user", default=BTC_STRATUM_USER, help="pool worker/account")
    auto.add_argument("--password", default=BTC_STRATUM_PASSWORD)
    auto.add_argument("--retry-delay", type=float, default=5.0)

    btc.add_argument("--url", default=BTC_STRATUM_URL, help="stratum+tcp://host:port or stratum+ssl://host:port")
    btc.add_argument("--user", default=BTC_STRATUM_USER, help="pool worker/account identifier")
    btc.add_argument("--password", default=BTC_STRATUM_PASSWORD)
    send = sub.add_parser("send", help="validate and display a transaction")
    send.add_argument("sender"); send.add_argument("recipient"); send.add_argument("amount", type=int)
    args = parser.parse_args()
    try:
        if args.command == "doctor":
            print("[DOCTOR] Python:", __import__("sys").version.split()[0])
            print("[DOCTOR] blake3:", "OK" if blake3 is not None else "MISSING")
            print("[DOCTOR] scrypt:", "OK" if hasattr(hashlib, "scrypt") else "MISSING")
            print(f"[DOCTOR] data_dir: {DATA_DIR.resolve()}")
            for label, host, port in (("P2P", P2P_HOST, P2P_PORT), ("CONTROL", CONTROL_HOST, CONTROL_PORT), ("SHARES", SHARE_HOST, SHARE_PORT)):
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        probe.bind((host, port))
                    print(f"[DOCTOR] {label}: {host}:{port} AVAILABLE")
                except OSError as exc:
                    print(f"[DOCTOR] {label}: {host}:{port} UNAVAILABLE ({exc})")
            if blake3 is None:
                print("[DOCTOR] Install dependency: python3 -m pip install blake3")
                return 2
            return 0
        if args.command == "all":
            run_all_automation(args.url, args.user, args.password, args.retry_delay, not args.no_btc)
            return 0
        if args.command == "automate": automate(); return 0
        if args.command == "joatt-btc-yield-auto":
            run_joatt_btc_yield_automation(
                args.url, args.user, args.password, args.retry_delay
            )
            return 0
        if args.command == "btc-yield-auto":
            run_btc_yield_automation(
                args.url, args.user, args.password, args.retry_delay
            )
            return 0
        if args.command == "btc-mine":
            miner = BitcoinStratumMiner(args.url, args.user, args.password)
            print("[BTC STRATUM] Real Bitcoin SHA-256d mining enabled.")
            print("[BTC STRATUM] Accepted genuine Bitcoin shares feed pool credit; local btc_transfer=false.")
            try:
                miner.run()
            finally:
                miner.close()
            return 0
        # Repair and validation must be able to inspect an invalid stored chain.
        chain = CythanMainnet(strict=args.command not in ("repair", "validate"))
        if args.command == "init": print(f"[CHAIN] initialized height={len(chain.chain)-1}"); print(chain.validation_report()); return 0
        if args.command == "status":
            print(json.dumps({"coin":COIN_NAME,"ticker":COIN_TICKER,"network":NETWORK,"chain_id":CHAIN_ID,"height":len(chain.chain)-1,"target":f"{chain.current_target():064x}","validation":chain.validate_diagnostic()}, indent=2)); return 0
        if args.command == "validate": print(chain.validation_report()); return 0 if chain.validate() else 2
        if args.command == "repair":
            repaired=chain.repair_chain_hash_links()
            if repaired: chain.save()
            print(f"[REPAIR] repaired={repaired}"); print(chain.validation_report()); return 0 if chain.validate() else 2
        if args.command == "wallet":
            pair=cyx_height_keypair(len(chain.chain), chain.latest.hash)
            print(json.dumps({"height":pair["height"],"public_key":pair["public_key"],"address":pair["address"]}, indent=2)); return 0
        if args.command == "send":
            tx=make_transaction(args.sender,args.recipient,args.amount); print(json.dumps(tx,indent=2)); return 0
        if args.command == "mine":
            ok=chain.mine_block(); print(chain.validation_report()); return 0 if ok and chain.validate() else 2
    except Exception as error:
        print(f"[ERROR] {error}"); return 1
    return 1

# ============================================================
# ENTRY POINT
# ============================================================
if __name__ == "__main__":
    raise SystemExit(cli_main())
