"""AI credentials in the operating system's credential vault."""


import sys
import json
from typing import Any

from artisanlib.bullet_ai import AIError, PROVIDER_NAMES


from artisanlib.bullet_ai_i18n import tr

class AIKeyStore:
    SERVICE = 'jp.hatte.artisan.bulletai'

    def __init__(self) -> None:
        self._backend: Any = None

    def _vault(self) -> Any:
        if self._backend is None:
            # Select OS vaults explicitly, including in frozen builds. A user-installed
            # plaintext keyring backend must not receive the application's keys.
            if sys.platform == 'darwin':
                from keyring.backends.macOS import Keyring
                self._backend = Keyring()
            elif sys.platform == 'win32':
                from keyring.backends.Windows import WinVaultKeyring
                self._backend = WinVaultKeyring()
            else:
                from keyring.backends.SecretService import Keyring
                self._backend = Keyring()
        return self._backend

    @staticmethod
    def _account(provider: str) -> str:
        if provider not in PROVIDER_NAMES:
            raise AIError(tr('Select an AI provider.'))
        return 'api-key/' + provider

    def get(self, provider: str) -> str:
        try:
            return self._vault().get_password(self.SERVICE, self._account(provider)) or ''
        except Exception as exc:  # Backends raise platform-specific exceptions.
            raise AIError(tr('Could not read the saved API key. Check your OS credential store.')) from exc

    def save(self, provider: str, key: str) -> None:
        if not key.strip():
            raise AIError(tr('Enter the API key you want to save.'))
        try:
            self._vault().set_password(self.SERVICE, self._account(provider), key.strip())
        except Exception as exc:
            raise AIError(tr('Could not save the API key. Check access to your OS credential store.')) from exc

    def delete(self, provider: str) -> None:
        try:
            vault = self._vault()
            account = self._account(provider)
            if vault.get_password(self.SERVICE, account) is not None:
                vault.delete_password(self.SERVICE, account)
        except Exception as exc:
            raise AIError(tr('Could not delete the API key. Check your OS credential store.')) from exc

    def get_chatgpt_session(self) -> dict[str, Any] | None:
        try:
            raw = self._vault().get_password(self.SERVICE, 'chatgpt-oauth')
            if raw is None:
                return None
            session = json.loads(raw)
            if not isinstance(session, dict) or not isinstance(session.get('accounts'), list):
                raise ValueError('Invalid session')
            for account in session['accounts']:
                if not isinstance(account, dict) or not isinstance(account.get('client_id'), str):
                    raise ValueError('Invalid account')
                if not isinstance(account.get('expires_at', 0), (int, float)):
                    raise ValueError('Invalid expiry')
            return session
        except Exception as exc:
            raise AIError(tr('Could not read the saved ChatGPT connection. Reconnect your account.')) from exc

    def save_chatgpt_session(self, session: dict[str, Any]) -> None:
        try:
            self._vault().set_password(self.SERVICE, 'chatgpt-oauth', json.dumps(session))
        except Exception as exc:
            raise AIError(tr('Could not save the ChatGPT connection. Check Keychain access.')) from exc

    def delete_chatgpt_session(self) -> None:
        try:
            vault = self._vault()
            if vault.get_password(self.SERVICE, 'chatgpt-oauth') is not None:
                vault.delete_password(self.SERVICE, 'chatgpt-oauth')
        except Exception as exc:
            raise AIError(tr('Could not delete the saved ChatGPT connection.')) from exc
