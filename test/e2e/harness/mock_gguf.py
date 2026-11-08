"""Synthetic binary GGUF file generator for E2E testing."""

import struct
from pathlib import Path
from typing import Dict, Any, Union


# GGUF Value Types per specification
GGUF_TYPE_UINT8 = 0
GGUF_TYPE_INT8 = 1
GGUF_TYPE_UINT16 = 2
GGUF_TYPE_INT16 = 3
GGUF_TYPE_UINT32 = 4
GGUF_TYPE_INT32 = 5
GGUF_TYPE_FLOAT32 = 6
GGUF_TYPE_BOOL = 7
GGUF_TYPE_STRING = 8
GGUF_TYPE_ARRAY = 9
GGUF_TYPE_UINT64 = 10
GGUF_TYPE_INT64 = 11
GGUF_TYPE_FLOAT64 = 12


def _pack_str(s: str) -> bytes:
    encoded = s.encode("utf-8")
    return struct.pack("<Q", len(encoded)) + encoded


def create_mock_gguf(
    filepath: Union[str, Path],
    architecture: str = "spark2_5",
    quantization: str = "Q4_K_M",
    block_count: int = 33,
    expert_count: int = 0,
    context_length: int = 32768,
    extra_metadata: Dict[str, Any] = None,
    corrupt_magic: bool = False,
    truncate: bool = False,
    version: int = 3,
) -> Path:
    """Create a synthetic, specification-conformant .gguf binary file."""
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)

    magic = b"FUZZ" if corrupt_magic else b"GGUF"
    header = bytearray(magic)
    header += struct.pack("<I", version)  # Version (uint32)
    header += struct.pack("<Q", 0)        # Tensor count (uint64)

    metadata = {
        "general.architecture": architecture,
        "general.file_type": 15,          # e.g., Q4_K_M code
        "general.quantization_version": 2,
        f"{architecture}.block_count": block_count,
        f"{architecture}.context_length": context_length,
    }
    if expert_count > 0:
        metadata[f"{architecture}.expert_count"] = expert_count
        metadata[f"{architecture}.expert_used_count"] = 2
    if extra_metadata:
        metadata.update(extra_metadata)

    kv_count = len(metadata)
    header += struct.pack("<Q", kv_count)

    for k, v in metadata.items():
        header += _pack_str(k)
        if isinstance(v, str):
            header += struct.pack("<I", GGUF_TYPE_STRING)
            header += _pack_str(v)
        elif isinstance(v, int):
            header += struct.pack("<I", GGUF_TYPE_UINT32)
            header += struct.pack("<I", v)
        elif isinstance(v, bool):
            header += struct.pack("<I", GGUF_TYPE_BOOL)
            header += struct.pack("<B", 1 if v else 0)
        else:
            header += struct.pack("<I", GGUF_TYPE_STRING)
            header += _pack_str(str(v))

    if truncate:
        header = header[: len(header) // 2]

    with open(path, "wb") as f:
        f.write(header)

    return path


def parse_mock_gguf_header(filepath: Union[str, Path]) -> Dict[str, Any]:
    """Lightweight parser to verify synthetic or real GGUF header metadata."""
    path = Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != b"GGUF":
            raise ValueError(f"Invalid GGUF magic bytes: {magic}")
        version = struct.unpack("<I", f.read(4))[0]
        if version not in (2, 3):
            raise ValueError(f"Unsupported GGUF version: {version}")
        tensor_count = struct.unpack("<Q", f.read(8))[0]
        kv_count = struct.unpack("<Q", f.read(8))[0]

        meta: Dict[str, Any] = {
            "version": version,
            "tensor_count": tensor_count,
            "kv_count": kv_count,
            "metadata": {},
        }

        for _ in range(kv_count):
            k_len = struct.unpack("<Q", f.read(8))[0]
            key = f.read(k_len).decode("utf-8", errors="replace")
            val_type = struct.unpack("<I", f.read(4))[0]

            if val_type == GGUF_TYPE_STRING:
                v_len = struct.unpack("<Q", f.read(8))[0]
                val = f.read(v_len).decode("utf-8", errors="replace")
            elif val_type in (GGUF_TYPE_UINT32, GGUF_TYPE_INT32):
                val = struct.unpack("<I", f.read(4))[0]
            elif val_type == GGUF_TYPE_UINT64:
                val = struct.unpack("<Q", f.read(8))[0]
            elif val_type == GGUF_TYPE_BOOL:
                val = bool(struct.unpack("<B", f.read(1))[0])
            else:
                # Skip unknown types
                val = f"<type {val_type}>"
            meta["metadata"][key] = val

        return meta
