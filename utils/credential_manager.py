# utils/credential_manager.py
"""
Secure credential management for TDR Processor.

Provides secure storage and retrieval of sensitive credentials using:
1. Windows Credential Manager (via keyring library) - preferred
2. Environment variables - fallback
3. Session-only storage - for testing without persistence

NEVER stores passwords in plain text files.
"""

import os
import logging
from typing import Optional, Tuple

# Service name for keyring storage
SERVICE_NAME = "TDR_Processor"
SMTP_USER_KEY = "smtp_user"
SMTP_PASS_KEY = "smtp_pass"

USER_VARIABLE = "TDR_SMTP_USER"
PASSWORD_VARIABLE = "TDR_SMTP_PASSWORD"
OLD_PASSWORD_VARIABLE = "TDR_SMTP_PASS"  # name documented before 3.2.2, still read

# Try to import keyring, but don't fail if not available
try:
    import keyring

    KEYRING_AVAILABLE = True
except ImportError:
    KEYRING_AVAILABLE = False
    logging.warning("keyring library not available. Using environment variables only.")


def environment_password() -> str:
    """The mail password from the environment, under its current or its earlier name."""
    return os.getenv(PASSWORD_VARIABLE) or os.getenv(OLD_PASSWORD_VARIABLE) or ""


def save_smtp_credentials(smtp_user: str, smtp_pass: str) -> bool:
    """
    Securely save SMTP credentials.

    Uses Windows Credential Manager (keyring) if available,
    otherwise sets environment variables for current session only.

    Args:
        smtp_user: SMTP username (email address)
        smtp_pass: SMTP password or app-specific password

    Returns:
        True if saved successfully, False otherwise
    """
    if not smtp_user or not smtp_pass:
        logging.warning("Cannot save empty credentials")
        return False

    try:
        if KEYRING_AVAILABLE:
            # Save to Windows Credential Manager (secure, persistent)
            keyring.set_password(SERVICE_NAME, SMTP_USER_KEY, smtp_user)
            keyring.set_password(SERVICE_NAME, SMTP_PASS_KEY, smtp_pass)
            logging.info("SMTP credentials saved to Windows Credential Manager")
            return True
        else:
            # Fallback: Set environment variables (session only)
            os.environ[USER_VARIABLE] = smtp_user
            os.environ[PASSWORD_VARIABLE] = smtp_pass
            logging.info("SMTP credentials set for current session (env vars)")
            return True
    except Exception as e:
        logging.error(f"Failed to save credentials: {type(e).__name__}")
        return False


def get_smtp_credentials() -> Optional[Tuple[str, str]]:
    """
    Retrieve SMTP credentials securely.

    Checks in order:
    1. Environment variables (TDR_SMTP_USER, TDR_SMTP_PASSWORD)
    2. Windows Credential Manager (keyring)

    Returns:
        Tuple of (smtp_user, smtp_pass) if found, None otherwise
    """
    # First check environment variables (highest priority - allows override)
    env_user = os.getenv(USER_VARIABLE)
    env_pass = environment_password()

    if env_user and env_pass:
        return (env_user, env_pass)

    # Then check keyring
    if KEYRING_AVAILABLE:
        try:
            kr_user = keyring.get_password(SERVICE_NAME, SMTP_USER_KEY)
            kr_pass = keyring.get_password(SERVICE_NAME, SMTP_PASS_KEY)

            if kr_user and kr_pass:
                return (kr_user, kr_pass)
        except Exception as e:
            logging.debug(f"Keyring retrieval error: {type(e).__name__}")

    return None


def delete_smtp_credentials() -> bool:
    """
    Remove stored SMTP credentials.

    Clears both environment variables and keyring storage.

    Returns:
        True if deletion successful, False otherwise
    """
    try:
        # Clear environment variables
        for name in (USER_VARIABLE, PASSWORD_VARIABLE, OLD_PASSWORD_VARIABLE):
            os.environ.pop(name, None)

        # Clear keyring
        if KEYRING_AVAILABLE:
            try:
                keyring.delete_password(SERVICE_NAME, SMTP_USER_KEY)
            except keyring.errors.PasswordDeleteError:
                pass  # Already deleted or never existed
            try:
                keyring.delete_password(SERVICE_NAME, SMTP_PASS_KEY)
            except keyring.errors.PasswordDeleteError:
                pass

        logging.info("SMTP credentials cleared")
        return True
    except Exception as e:
        logging.error(f"Failed to delete credentials: {type(e).__name__}")
        return False


def has_stored_credentials() -> bool:
    """
    Check if SMTP credentials are stored (without retrieving them).

    Returns:
        True if credentials exist, False otherwise
    """
    return get_smtp_credentials() is not None


def get_credential_storage_info() -> str:
    """
    Get information about how credentials are stored.

    Returns:
        Human-readable string describing storage method and backend.
        Uses platform-appropriate terminology (keyring supports Windows
        Credential Manager, macOS Keychain, and Linux Secret Service).
    """
    if os.getenv(USER_VARIABLE) and environment_password():
        return "Environment Variables"

    if KEYRING_AVAILABLE:
        try:
            if keyring.get_password(SERVICE_NAME, SMTP_USER_KEY):
                return "System Secure Storage (Keyring)"
        except Exception:
            pass

    return "Not Configured"
