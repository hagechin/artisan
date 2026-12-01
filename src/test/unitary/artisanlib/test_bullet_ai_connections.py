"""Provider, credential-vault, and OIDC regression cases without external calls."""
import json
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from artisanlib.bullet_ai import AIConfig, AIError, build_request, parse_answer, parse_models
from artisanlib.bullet_ai_credentials import AIKeyStore
from artisanlib.bullet_ai_login import ISSUER, authorization_url, b64url, callback_result, token_session, validate_identity


class ProviderTests(unittest.TestCase):
    def test_gemini_native_roles_headers_and_private_thought(self):
        messages = [{'role': 'user', 'content': '質問'}, {'role': 'assistant', 'content': '回答'}, {'role': 'user', 'content': '続き'}]
        api = build_request(AIConfig('gemini', 'gemini-test', 'google-secret'), messages, {'source': 'profile'})
        self.assertEqual(api.url, 'https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent')
        self.assertEqual(api.headers['x-goog-api-key'], 'google-secret')
        self.assertNotIn('google-secret', api.url + api.body.decode() + repr(api))
        body = json.loads(api.body)
        self.assertEqual([turn['role'] for turn in body['contents']], ['user', 'model', 'user'])
        self.assertIn('roast_snapshot', body['contents'][-1]['parts'][0]['text'])
        answer = parse_answer('gemini', json.dumps({'candidates': [{'finishReason': 'MAX_TOKENS', 'content': {'parts': [
            {'text': 'private', 'thought': True}, {'text': '公開する提案'}]}}]}).encode())
        self.assertEqual(answer.text, '公開する提案')
        self.assertTrue(answer.incomplete)

    def test_gateway_responses_and_text_model_catalog(self):
        api = build_request(AIConfig('lolipop', 'provider/model', 'gateway-secret'), [{'role': 'user', 'content': '焙煎案'}], None)
        self.assertEqual(api.url, 'https://ai-gateway.lolipop.jp/v1/responses')
        self.assertEqual(api.headers['Authorization'], 'Bearer gateway-secret')
        self.assertNotIn('anthropic-version', api.headers)
        self.assertNotIn('store', json.loads(api.body))
        models, _ = parse_models('lolipop', json.dumps({'data': [
            {'id': 'auto'}, {'id': 'text-model', 'output_modality': 'text'}, {'id': 'video', 'output_modality': 'video'}]}).encode())
        self.assertEqual(models, ['auto', 'text-model'])

    def test_path_injection_and_bad_credentials_are_rejected(self):
        for model, key in [('gemini/../../other', 'key'), ('gemini?key=secret', 'key'), ('gemini', 'bad key'), ('gemini', '日本語')]:
            with self.subTest(model=model), self.assertRaises(AIError):
                build_request(AIConfig('gemini', model, key), [{'role': 'user', 'content': 'test'}], None)

    def test_model_retirement_pagination_and_malformed_lists(self):
        models, cursor = parse_models('anthropic', json.dumps({'data': [
            {'id': 'claude-old', 'lifecycle': 'retired'}, {'id': 'claude-current', 'lifecycle': 'active'}],
            'has_more': True, 'last_id': 'claude-current'}).encode())
        self.assertEqual((models, cursor), (['claude-current'], 'claude-current'))
        for raw in (b'not json', b'{"data":null}', b'{"error":{"message":"secret"}}'):
            with self.subTest(raw=raw), self.assertRaises(AIError) as error:
                parse_models('openai', raw)
            self.assertNotIn('secret', str(error.exception))

    def test_partial_or_failed_stream_is_not_success(self):
        for event in ({'type': 'response.output_text.delta', 'delta': 'partial'},
                      {'type': 'response.failed', 'response': {'error': {'message': 'secret'}}}):
            with self.subTest(event=event), self.assertRaises(AIError) as error:
                parse_answer('openai', ('data: ' + json.dumps(event) + '\n\n').encode())
            self.assertNotIn('secret', str(error.exception))


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = cls.key.public_key().public_numbers()
        cls.jwks = {'keys': [{'kty': 'RSA', 'kid': 'test', 'alg': 'RS256',
            'n': b64url(numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, 'big')),
            'e': b64url(numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, 'big'))}]}

    def token(self, **changes):
        claims = {'iss': ISSUER, 'aud': 'oaiapp_test', 'exp': time.time() + 600, 'sub': 'verified-user',
                  'nonce': 'expected', 'email': 'test@example.test', **changes}
        head = b64url(json.dumps({'alg': 'RS256', 'kid': 'test'}).encode())
        payload = b64url(json.dumps(claims).encode())
        message = (head + '.' + payload).encode()
        signature = self.key.sign(message, padding.PKCS1v15(), hashes.SHA256())
        return head + '.' + payload + '.' + b64url(signature)

    def test_signed_identity_and_claim_validation(self):
        self.assertEqual(validate_identity(self.token(), self.jwks, 'oaiapp_test', 'expected')['sub'], 'verified-user')
        for changes in ({'iss': 'https://other.test'}, {'aud': 'another-client'}, {'exp': 0},
                        {'nonce': 'wrong'}, {'sub': ''}, {'iat': time.time() + 300}):
            with self.subTest(changes=changes), self.assertRaises(AIError):
                validate_identity(self.token(**changes), self.jwks, 'oaiapp_test', 'expected')

    def test_forged_identity_and_unknown_key_are_rejected(self):
        token = self.token()
        head, _, signature = token.split('.')
        modified = head + '.' + b64url(json.dumps({'sub': 'attacker'}).encode()) + '.' + signature
        for candidate, keys in ((modified, self.jwks), (token, {'keys': []})):
            with self.subTest(candidate=candidate), self.assertRaises(AIError):
                validate_identity(candidate, keys, 'oaiapp_test', 'expected')

    def test_callback_state_client_path_and_duplicate_parameters(self):
        self.assertEqual(callback_result('/auth/callback?code=c&client_id=oaiapp_test&state=s', 's'), ('c', 'oaiapp_test'))
        for target in ('/callback?code=c&state=s', '/auth/callback?code=c&state=wrong&client_id=oaiapp_test',
                       '/auth/callback?code=c&state=s&state=s&client_id=oaiapp_test',
                       '/auth/callback?code=c&state=s&client_id=dynamic_agent_client',
                       '/auth/callback?code=c&state=s&client_id=another', '/auth/callback?error=access_denied&state=s'):
            with self.subTest(target=target), self.assertRaises(AIError):
                callback_result(target, 's', 'oaiapp_test')

    def test_pkce_host_and_returning_client(self):
        url = authorization_url('urn:uuid:test', 'http://127.0.0.1:123/auth/callback', 'state', 'nonce', 'verifier', {})
        args = parse_qs(urlsplit(url).query)
        self.assertEqual(args['client_id'], ['dynamic_agent_client'])
        self.assertEqual(args['ext_agent_host_id'], ['urn:uuid:test'])
        self.assertEqual(args['code_challenge_method'], ['S256'])
        self.assertNotIn('verifier', url)
        returning = parse_qs(urlsplit(authorization_url('host', 'callback', 's', 'n', 'v', {'client_id': 'oaiapp_saved'})).query)
        self.assertEqual(returning['client_id'], ['oaiapp_saved'])
        self.assertNotIn('agent_name_hint', returning)

    def test_plan_scope_identity_and_refresh_rotation(self):
        data = {'token_type': 'Bearer', 'access_token': 'access', 'refresh_token': 'refresh',
                'id_token': self.token(), 'expires_in': 3600, 'scope': 'openid chatgpt.tokens.use.direct'}
        session = token_session(data, 'oaiapp_test', {}, 'expected', self.jwks)
        self.assertEqual(session['subject'], 'verified-user')
        with self.assertRaises(AIError):
            token_session({**data, 'scope': 'openid'}, 'oaiapp_test', {}, 'expected', self.jwks)
        with self.assertRaises(AIError):
            token_session(data, 'oaiapp_test', {'subject': 'different-user'}, 'expected', self.jwks)
        refreshed = token_session({'token_type': 'Bearer', 'access_token': 'new-access',
            'refresh_token': 'rotated', 'expires_in': 3600}, 'oaiapp_test', session, None, {})
        self.assertEqual(refreshed['refresh_token'], 'rotated')
        self.assertEqual(refreshed['subject'], session['subject'])
        self.assertEqual(refreshed['scopes'], session['scopes'])


class VaultTests(unittest.TestCase):
    def test_api_keys_and_oauth_are_separate_and_deletion_is_idempotent(self):
        class Vault:
            def __init__(self):
                self.values = {}
            def get_password(self, service, account):
                return self.values.get((service, account))
            def set_password(self, service, account, value):
                self.values[service, account] = value
            def delete_password(self, service, account):
                del self.values[service, account]
        store = AIKeyStore()
        store._backend = Vault()
        store.save('openai', 'api-secret')
        store.save('lolipop', 'gateway-secret')
        session = {'accounts': [{'client_id': 'oaiapp_test', 'access_token': 'oauth-secret', 'expires_at': time.time() + 60}]}
        store.save_chatgpt_session(session)
        self.assertEqual(store.get_chatgpt_session(), session)
        self.assertEqual(store.get('openai'), 'api-secret')
        store.delete('openai')
        store.delete('openai')
        self.assertEqual(store.get('openai'), '')
        self.assertEqual(store.get('lolipop'), 'gateway-secret')
        store.delete_chatgpt_session()
        self.assertIsNone(store.get_chatgpt_session())
