"""Minimal macOS Keychain wrapper; secrets never enter WCC config files."""

import subprocess


class ModelKeychain:
    service = "org.wecomcatch.model-api-key"

    def __init__(self, profile_id: str = "default"):
        normalized = "".join(
            character
            for character in str(profile_id or "default")
            if character.isalnum() or character in {"-", "_", "."}
        )
        self.account = (
            "openai-compatible" if normalized == "default" else (normalized or "openai-compatible")
        )

    def save(self, secret: str) -> None:
        if not secret:
            raise ValueError("API key cannot be empty")
        result = subprocess.run(
            [
                "/usr/bin/security",
                "add-generic-password",
                "-U",
                "-s",
                self.service,
                "-a",
                self.account,
                "-w",
                secret,
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError("failed to save model key")

    def load(self) -> str:
        result = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                self.service,
                "-a",
                self.account,
                "-w",
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError("model key is not configured")
        return result.stdout.rstrip("\n")

    def exists(self) -> bool:
        result = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                self.service,
                "-a",
                self.account,
            ],
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return result.returncode == 0

    def delete(self) -> None:
        result = subprocess.run(
            [
                "/usr/bin/security",
                "delete-generic-password",
                "-s",
                self.service,
                "-a",
                self.account,
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode not in {0, 44}:
            raise RuntimeError("failed to delete model key")
