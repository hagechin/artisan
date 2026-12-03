"""OpenAI's public-client Sign in with ChatGPT flow for a local OSS app."""


import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from PyQt6.QtCore import QObject, QLockFile, QStandardPaths, pyqtSignal

from artisanlib.bullet_ai import AIError
from artisanlib.bullet_ai_credentials import AIKeyStore

from artisanlib.bullet_ai_i18n import tr

ISSUER = 'https://auth.openai.com'
TOKEN_URL = ISSUER + '/api/accounts/oauth/token'
RESOURCE = 'https://api.openai.com/v1'
SCOPES = 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def decode64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def authorization_url(host_id: str, callback: str, state: str, nonce: str,
                      verifier: str, previous: dict[str, Any]) -> str:
    params = {
        'client_id': previous.get('client_id') or 'dynamic_agent_client',
        'ext_agent_host_id': host_id, 'response_type': 'code',
        'redirect_uri': callback, 'scope': SCOPES, 'resource': RESOURCE,
        'state': state, 'nonce': nonce, 'code_challenge_method': 'S256',
        'code_challenge': b64url(hashlib.sha256(verifier.encode('ascii')).digest()),
    }
    if previous.get('client_id'):
        if previous.get('email'):
            params['login_hint'] = previous['email']
        if previous.get('id_token'):
            params['id_token_hint'] = previous['id_token']
    else:
        params['agent_name_hint'] = 'Artisan Roast AI'
    return ISSUER + '/api/accounts/authorize?' + urlencode(params)


def callback_result(target: str, state: str, previous_client: str = '') -> tuple[str, str]:
    """Validate the transaction before accepting a code or an OAuth error."""
    parsed = urlsplit(target)
    if parsed.path != '/auth/callback' or len(target) > 16000:
        raise AIError(tr('The authentication callback address is invalid.'))
    values = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=12)
    if any(len(value) != 1 for value in values.values()):
        raise AIError(tr('The authentication response is invalid.'))
    if not secrets.compare_digest(values.get('state', [''])[0].encode('utf-8'), state.encode('utf-8')):
        raise AIError(tr('The authentication verification data does not match.'))
    if values.get('error'):
        raise AIError(tr('The ChatGPT connection was not authorized. You can reconnect from the app.'))
    code = values.get('code', [''])[0]
    client = values.get('client_id', [previous_client])[0]
    if not code or not client or client == 'dynamic_agent_client':
        raise AIError(tr('ChatGPT app registration is incomplete. Connect again.'))
    if previous_client and client != previous_client:
        raise AIError(tr('The account registration does not match.'))
    return code, client


def validate_identity(token: str, jwks: dict[str, Any], client: str,
                      nonce: str | None) -> dict[str, Any]:
    """Validate the signed OIDC identity, without trusting unverified claims."""
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        if len(token) > 64000:
            raise ValueError('Token too large')
        encoded_header, encoded_claims, signature = token.split('.')
        header = json.loads(decode64(encoded_header))
        claims = json.loads(decode64(encoded_claims))
        if header.get('alg') != 'RS256' or not header.get('kid'):
            raise ValueError('Unsupported token signature')
        keys = [key for key in jwks['keys'] if key.get('kid') == header['kid']
                and key.get('kty') == 'RSA' and key.get('use', 'sig') == 'sig'
                and key.get('alg', 'RS256') == 'RS256']
        if len(keys) != 1:
            raise ValueError('Unknown signing key')
        key = keys[0]
        public_key = rsa.RSAPublicNumbers(int.from_bytes(decode64(key['e']), 'big'),
                                         int.from_bytes(decode64(key['n']), 'big')).public_key()
        public_key.verify(decode64(signature), (encoded_header + '.' + encoded_claims).encode('ascii'),
                          padding.PKCS1v15(), hashes.SHA256())
        audience = claims.get('aud', [])
        audience = [audience] if isinstance(audience, str) else audience
        if claims.get('iss') != ISSUER or client not in audience:
            raise ValueError('Invalid issuer or audience')
        if claims.get('azp', client) != client or (len(audience) > 1 and claims.get('azp') != client):
            raise ValueError('Invalid authorized party')
        if not isinstance(claims.get('exp'), (int, float)) or claims['exp'] <= time.time():
            raise ValueError('Expired identity')
        if claims.get('nbf', 0) > time.time() + 30 or claims.get('iat', 0) > time.time() + 30:
            raise ValueError('Identity is not valid yet')
        if nonce is not None and not secrets.compare_digest(str(claims.get('nonce', '')), nonce):
            raise ValueError('Invalid nonce')
        if not isinstance(claims.get('sub'), str) or not claims['sub']:
            raise ValueError('Missing subject')
        return claims
    except Exception as exc:
        raise AIError(tr('Could not verify the ChatGPT account. Reconnect your account.')) from exc


def token_session(data: dict[str, Any], client: str, previous: dict[str, Any],
                  nonce: str | None, jwks: dict[str, Any]) -> dict[str, Any]:
    if (not isinstance(data.get('token_type'), str) or data['token_type'].lower() != 'bearer' or
            not isinstance(data.get('access_token'), str) or not data['access_token'] or
            not isinstance(data.get('refresh_token', ''), str) or
            not isinstance(data.get('scope', ''), str)):
        raise AIError(tr('Could not obtain ChatGPT credentials.'))
    scopes = data.get('scope', ' '.join(previous.get('scopes', []))).split()
    if 'chatgpt.tokens.use.direct' not in scopes:
        raise AIError(tr('ChatGPT plan access is not authorized. Approve access on the connection screen.'))
    result = {**previous, 'client_id': client}
    if data.get('id_token'):
        identity = validate_identity(data['id_token'], jwks, client, nonce)
        if previous.get('subject') and identity['sub'] != previous['subject']:
            raise AIError(tr('The selected ChatGPT account does not match the authentication result.'))
        result.update(subject=identity['sub'], email=identity.get('email', ''), id_token=data['id_token'])
    elif nonce is not None:
        raise AIError(tr('No ChatGPT account information was returned.'))
    lifetime = float(data.get('expires_in', 0))
    if not 0 < lifetime <= 86400:
        raise AIError(tr('Could not read the ChatGPT credential expiry time.'))
    result.update(access_token=data['access_token'], refresh_token=data.get('refresh_token', previous.get('refresh_token', '')),
                  scopes=scopes, expires_at=time.time() + lifetime)
    return result


class ChatGPTLogin(QObject):
    browser_requested = pyqtSignal(str)
    succeeded = pyqtSignal(dict)
    failed = pyqtSignal(str)
    disconnected = pyqtSignal(bool)

    def __init__(self, store: AIKeyStore, host_id: str, previous: dict[str, Any] | None,
                 action: str = 'login', parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.host_id = host_id
        self.previous = previous or {}
        self.action = action
        self.cancelled = threading.Event()

    def start(self) -> None:
        # A daemon can finish a timed-out HTTP operation during application shutdown
        # without keeping the process alive or destroying a running QThread.
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self) -> None:
        self.cancelled.set()

    @staticmethod
    def _json(response: Any) -> dict[str, Any]:
        response.raise_for_status()
        if len(response.content) > 1024 * 1024:
            raise AIError(tr('The authentication service response is too large.'))
        data = response.json()
        if not isinstance(data, dict) or data.get('error'):
            raise AIError(tr('Could not connect to ChatGPT. Reconnect your account.'))
        return data

    def _run(self) -> None:
        try:
            import requests
            directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)) / 'h.coffee/ArtisanBulletAI'
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            lock = QLockFile(str(directory / 'chatgpt-session.lock'))
            if not lock.tryLock(0):
                raise AIError(tr('Another window is refreshing the ChatGPT connection. Wait and try again.'))
            try:
                # Re-read under the lock to avoid racing a rotating refresh token
                # with another dock, app instance, or standalone history demo.
                vault = self.store.get_chatgpt_session() or {'accounts': []}
                accounts = vault.get('accounts', [])
                client = self.previous.get('client_id', '')
                previous = next((account for account in accounts if account.get('client_id') == client), self.previous)
                with requests.Session() as http:
                    if self.action == 'disconnect':
                        confirmed = self._revoke(http, previous)
                        previous = {key: previous[key] for key in ('client_id', 'subject', 'email') if key in previous}
                        self._save_account(vault, previous)
                        self.disconnected.emit(confirmed)
                        return
                    if self.action == 'refresh' and previous.get('expires_at', 0) > time.time() + 60:
                        result = previous
                    else:
                        result = self._authorize(http, previous) if self.action == 'login' else self._refresh(http, previous)
                    if self.cancelled.is_set() and self.action == 'login':
                        self._revoke(http, result)
                        raise AIError(tr('The ChatGPT connection was canceled.'))
                    self._save_account(vault, result)
                    if self.cancelled.is_set():
                        raise AIError(tr('The ChatGPT connection was canceled.'))
                    self.succeeded.emit(result)
            finally:
                lock.unlock()
        except AIError as exc:
            self._emit_error(str(exc))
        except Exception:
            self._emit_error(tr('Could not connect to ChatGPT. Check your network and reconnect.'))

    def _emit_error(self, message: str) -> None:
        try:
            self.failed.emit(message)
        except RuntimeError:
            pass  # The owning window was closed while an HTTP operation finished.

    def _save_account(self, vault: dict[str, Any], account: dict[str, Any]) -> None:
        accounts = [item for item in vault.get('accounts', []) if item.get('client_id') != account['client_id']]
        accounts.append(account)
        self.store.save_chatgpt_session({'accounts': accounts, 'active_client_id': account['client_id']})

    def _authorize(self, http: Any, previous: dict[str, Any]) -> dict[str, Any]:
        state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        result: list[tuple[str, str]] = []
        errors: list[str] = []
        owner = self

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, _format: str, *args: Any) -> None:
                pass  # The callback URL includes a one-time authorization code.

            def do_GET(self) -> None:
                expected_host = '127.0.0.1:' + str(self.server.server_port)
                try:
                    if self.headers.get('Host') != expected_host:
                        raise AIError(tr('The authentication callback address is invalid.'))
                    accepted = callback_result(self.path, state, previous.get('client_id', ''))
                    if not result:
                        result.append(accepted)
                    message = tr('Checking authentication. Return to Artisan Roast AI.')
                    status = 200
                except (AIError, ValueError):
                    values = parse_qs(urlsplit(self.path).query)
                    if secrets.compare_digest(values.get('state', [''])[0].encode('utf-8'), state.encode('utf-8')) and values.get('error'):
                        errors.append(tr('The ChatGPT connection was not authorized.'))
                    message, status = tr('Could not finish authentication. Reconnect from the app.'), 400
                encoded = message.encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Content-Length', str(len(encoded)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(encoded)

        class LoopbackServer(HTTPServer):
            def get_request(self) -> Any:
                connection, address = super().get_request()
                connection.settimeout(2)
                return connection, address

        with LoopbackServer(('127.0.0.1', 0), Callback) as server:
            server.timeout = 0.3
            callback = f'http://127.0.0.1:{server.server_port}/auth/callback'
            self.browser_requested.emit(authorization_url(self.host_id, callback, state, nonce, verifier, previous))
            deadline = time.monotonic() + 180
            while not result and not errors and time.monotonic() < deadline and not self.cancelled.is_set():
                server.handle_request()
            if errors:
                raise AIError(errors[0])
            if owner.cancelled.is_set():
                raise AIError(tr('The ChatGPT connection was canceled.'))
            if not result:
                raise AIError(tr('Browser authentication did not finish within 3 minutes. Connect again.'))
        code, client = result[0]
        data = self._json(http.post(TOKEN_URL, data={
            'grant_type': 'authorization_code', 'client_id': client, 'code': code,
            'code_verifier': verifier, 'redirect_uri': callback, 'resource': RESOURCE,
        }, timeout=20, allow_redirects=False))
        jwks = self._json(http.get(ISSUER + '/.well-known/jwks.json', timeout=20, allow_redirects=False))
        return token_session(data, client, previous, nonce, jwks)

    def _refresh(self, http: Any, previous: dict[str, Any]) -> dict[str, Any]:
        if not previous.get('refresh_token'):
            raise AIError(tr('Reconnect to ChatGPT from Settings.'))
        data = self._json(http.post(TOKEN_URL, data={
            'grant_type': 'refresh_token', 'client_id': previous['client_id'],
            'refresh_token': previous['refresh_token'], 'resource': RESOURCE,
        }, timeout=20, allow_redirects=False))
        jwks = self._json(http.get(ISSUER + '/.well-known/jwks.json', timeout=20, allow_redirects=False)) if data.get('id_token') else {}
        return token_session(data, previous['client_id'], previous, None, jwks)

    def _revoke(self, http: Any, previous: dict[str, Any]) -> bool:
        if not previous.get('refresh_token'):
            return True
        try:
            discovery = self._json(http.get(ISSUER + '/.well-known/openid-configuration', timeout=10, allow_redirects=False))
            endpoint = discovery['revocation_endpoint']
            if urlsplit(endpoint).scheme != 'https' or urlsplit(endpoint).netloc != 'auth.openai.com':
                return False
            response = http.post(endpoint, data={'token': previous['refresh_token'],
                'token_type_hint': 'refresh_token', 'client_id': previous['client_id']}, timeout=10, allow_redirects=False)
            return response.status_code == 200
        except Exception:
            return False
