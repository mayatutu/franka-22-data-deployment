"""BYOK credentials stay on the Client -> Policy Server connection."""
import ipaddress
import json
import os
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

API_URLS = {
    'openai': 'https://api.openai.com/v1',
    'xai': 'https://api.x.ai/v1',
    'anthropic': 'https://api.anthropic.com/v1',
}
FABLE_MODEL = 'claude-fable-5-2-droid'
FABLE_ROUTER_MODEL = 'claude-fable-5-2-'
FABLE_MODELS = (FABLE_MODEL, 'claude-fable-5-2', FABLE_ROUTER_MODEL)


def model_provider(name):
    return next((provider for prefix, provider in
                 [('gpt-', 'openai'), ('grok-', 'xai'), ('claude-', 'anthropic')]
                 if isinstance(name, str) and name.startswith(prefix)), None)


def resolve_model_keys(value):
    if not isinstance(value, Mapping):
        raise ValueError('llm_model_api_keys must map exact model names to a key or env:VARIABLE')
    result = {}
    for name, key in value.items():
        if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name)
                or model_provider(name) is None):
            raise ValueError('llm_model_api_keys requires an exact supported LLM model name')
        if not isinstance(key, str):
            raise ValueError('llm_model_api_keys values must be strings')
        if key.startswith('env:'):
            key = os.environ.get(key[4:], '')
        if key.strip():
            result[name] = key.strip()
    return result


def resolve_keys(value):
    if not isinstance(value, Mapping) or set(value) - API_URLS.keys():
        raise ValueError('llm_api_keys must map openai, xai, or anthropic to a key or env:VARIABLE')
    result = {}
    for provider, key in value.items():
        if not isinstance(key, str):
            raise ValueError('llm_api_keys values must be strings')
        if key.startswith('env:'):
            key = os.environ.get(key[4:], '')
        if key.strip():
            result[provider] = key.strip()
    return result


def require_secure_policy_url(url):
    parsed = urlsplit(url)
    try:
        loopback = ipaddress.ip_address(parsed.hostname or '').is_loopback
    except ValueError:
        loopback = parsed.hostname == 'localhost'
    if parsed.scheme != 'wss' and not (parsed.scheme == 'ws' and loopback):
        raise ValueError('LLM keys require wss:// or a loopback ws:// SSH tunnel to Policy Server')


def local_preparation(preparation, keys, policy_url, *, model_keys=None, account_logins=None,
                      use_local_action_contract=False):
    """Carry only the assigned model's local authentication; preserve Router identity."""
    model = preparation['model']
    if model.get('model_type', 'vla') != 'llm':
        if use_local_action_contract:
            return {**preparation, 'message': json.dumps({'client_options': {'use_local_action_contract': True}})}
        return preparation
    require_secure_policy_url(policy_url)
    name = model.get('name', '')
    provider = model_provider(name)
    logins = account_logins or {}
    options = {'use_local_action_contract': True} if use_local_action_contract else {}
    key = (model_keys or {}).get(name)
    if not key and name == FABLE_ROUTER_MODEL:
        # The current Router strips the rig suffix from its displayed policyId.
        # This observed preparation identity shares only Fable's dedicated key.
        key = (model_keys or {}).get(FABLE_MODEL)
    if (name in FABLE_MODELS or name == 'gpt-6.2-astra') and not key:
        raise ValueError(f'{name} requires its dedicated official Client API key (llm_model_api_keys)')
    if key:
        result = {**preparation, 'api_key': key}
        if options:
            result['message'] = json.dumps({'client_options': options})
        return result
    if provider == 'anthropic' and logins.get('anthropic') == 'claude-code':
        options['auth_method'] = 'claude-code'
        return {**preparation, 'message': json.dumps({'client_options': options})}
    key = keys.get(provider)
    account = (account_logins or {}).get(provider)
    if account == 'claude-code' and provider == 'anthropic':
        return {**preparation, 'llm_auth': 'claude-code'}
    if not key:
        raise ValueError('Assigned LLM has no matching Client API key')
    result = {**preparation, 'api_key': key}
    if options:
        result['message'] = json.dumps({'client_options': options})
    return result
