"""Local-only configuration inventory. Never refresh credentials or contact Google.

Outputs only allowlisted non-secret configuration and credential presence/type.
"""
import argparse
import configparser
import json
import os
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
RULES = {
    'GOOGLE_CLOUD_PROJECT': r'[a-z][a-z0-9-]{4,61}',
    'GCLOUD_PROJECT': r'[a-z][a-z0-9-]{4,61}',
    'GOOGLE_CLOUD_QUOTA_PROJECT': r'[a-z][a-z0-9-]{4,61}',
    'BIGQUERY_DATASET': r'[A-Za-z_][A-Za-z0-9_]{0,100}',
    'BIGQUERY_GEMINI_MODEL': r'gemini_[A-Za-z0-9_]{1,100}',
    'GEMINI_THINKING_LEVEL': r'(?:MINIMAL|LOW|MEDIUM|HIGH)',
    'GEMINI_MAX_OUTPUT_TOKENS': r'[0-9]{1,8}',
    'FIXED_SPOT_BOOST': r'-?[0-9]{1,5}(?:\.[0-9]{1,5})?',
    'KEYWORD_MATCH_SCALE': r'-?[0-9]{1,5}(?:\.[0-9]{1,5})?',
    'SPOT_LODGING_CAP': r'[0-9]{1,3}',
}


def public_config(values):
    return {key: (value if re.fullmatch(pattern, str(value)) else '[set; not displayed]')
            for key, pattern in RULES.items() if (value := values.get(key)) is not None}


def credential_summary(path):
    if not path or not Path(path).is_file():
        return {'exists': False}
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        kind = data.get('type')
        return {
            'exists': True, 'json_readable': True,
            'type': kind if kind in ('authorized_user', 'service_account', 'external_account',
                                    'impersonated_service_account') else 'other',
            'refresh_token_present': bool(data.get('refresh_token')),
            'private_key_present': bool(data.get('private_key')),
            'quota_project_id': public_config({'GOOGLE_CLOUD_QUOTA_PROJECT': data.get('quota_project_id')}).get('GOOGLE_CLOUD_QUOTA_PROJECT'),
            'token_validity': 'not_checked',
        }
    except (OSError, ValueError, AttributeError):
        return {'exists': True, 'json_readable': False}


def inspect_local():
    from dotenv import dotenv_values
    sdk = Path(os.environ.get('CLOUDSDK_CONFIG') or Path(os.environ.get('APPDATA', Path.home())) / 'gcloud')
    active = sdk / 'active_config'
    active_name = active.read_text(encoding='utf-8').strip() if active.is_file() else 'default'
    cfg_file = sdk / 'configurations' / ('config_' + active_name) if re.fullmatch(r'[A-Za-z0-9_-]+', active_name) else None
    config = configparser.ConfigParser(interpolation=None)
    if cfg_file and cfg_file.is_file():
        config.read(cfg_file, encoding='utf-8')
    adc_env = os.environ.get('GOOGLE_APPLICATION_CREDENTIALS')
    default_adc = sdk / 'application_default_credentials.json'
    dotenv_files = []
    for directory in (ROOT, *ROOT.parents):
        file = directory / '.env'
        if file.is_file():
            dotenv_files.append({'scope': 'application' if directory == ROOT else 'ancestor',
                                 'config': public_config(dotenv_values(file, interpolate=False))})
    return {
        'cloud_requests_executed': 0,
        'process_configuration': public_config(os.environ),
        'dotenv_files': dotenv_files,
        'gcloud_available': bool(shutil.which('gcloud') or shutil.which('gcloud.cmd')),
        'bq_available': bool(shutil.which('bq') or shutil.which('bq.cmd')),
        'gcloud_local_config_exists': bool(cfg_file and cfg_file.is_file()),
        'gcloud_account_configured': config.has_option('core', 'account'),
        'gcloud_project': public_config({'GOOGLE_CLOUD_PROJECT': config.get('core', 'project', fallback=None)}).get('GOOGLE_CLOUD_PROJECT'),
        'credential_environment_path_set': bool(adc_env),
        'credential_environment_file': credential_summary(adc_env),
        'well_known_adc': credential_summary(default_adc),
        'application_service_account_file_exists': (ROOT / 'service-account.json').is_file(),
        'repository_service_account_file_exists': (ROOT.parent / 'service-account.json').is_file(),
        'cloud_permission_status': 'not_verified',
        'billing_enabled': 'not_verified',
        'remote_endpoint': 'not_verified',
        'dataset_and_model_location': 'not_verified',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = json.dumps(inspect_local(), ensure_ascii=False, indent=2) + '\n'
    if args.output:
        allowed = (ROOT.parent / '_temp').resolve()
        output = args.output.resolve()
        if not output.is_relative_to(allowed):
            parser.error('Local environment inventory must remain under workspace _temp/')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(result, encoding='utf-8')
    print(result)


if __name__ == '__main__':
    main()
