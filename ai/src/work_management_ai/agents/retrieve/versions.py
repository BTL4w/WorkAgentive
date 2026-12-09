"""Pin the native retrieval protocol and its end-to-end deadline."""

RETRIEVE_LIVE_VERSION = "1.3.0"
RETRIEVE_LIVE_TIMEOUT_SECONDS = 90
RETRIEVE_TOOL_LOOP_MANIFESTS = {
    "1.2.0": "agent.v2.yaml",
    RETRIEVE_LIVE_VERSION: "agent.v1_3.yaml",
}


def retrieve_timeout_ceiling(version: str) -> int:
    if version == RETRIEVE_LIVE_VERSION:
        return RETRIEVE_LIVE_TIMEOUT_SECONDS
    return 40 if version in RETRIEVE_TOOL_LOOP_MANIFESTS else 25
