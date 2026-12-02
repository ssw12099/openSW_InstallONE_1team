"""Every API fixture logs in through the production endpoint; no authentication bypass."""
PASSWORD = 'offline-test-password-only'
_record = None


def login(client):
    global _record
    auth = client.app.state.auth
    if not auth.path.exists():
        if _record is None:
            auth.configure(PASSWORD)
            _record = auth.path.read_text(encoding='utf-8')
        else:
            from installone.security import private_directory
            private_directory(auth.path.parent)
            auth.path.write_text(_record, encoding='utf-8')
    status = client.get('/api/auth/status')
    assert status.status_code == 200
    response = client.post('/api/auth/login', json={'password': PASSWORD},
                           headers={'X-InstallONE-Token': status.json()['token']})
    assert response.status_code == 200, response.text
    return response
