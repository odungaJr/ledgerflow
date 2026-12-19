def test_status_false_before_any_account_exists(unauthenticated_client):
    resp = unauthenticated_client.get("/auth/status")
    assert resp.status_code == 200
    assert resp.json() == {"initialized": False, "registration": "open"}


def test_register_creates_bootstrap_account_and_sets_cookie(unauthenticated_client):
    resp = unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    assert resp.status_code == 201
    assert resp.json() == {"username": "moses"}
    assert "session_token" in resp.cookies

    assert unauthenticated_client.get("/auth/status").json() == {"initialized": True, "registration": "closed"}


def test_register_rejects_short_password(unauthenticated_client):
    resp = unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "short"})
    assert resp.status_code == 422


def test_register_allows_a_second_user_with_a_different_username(unauthenticated_client, open_registration):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.post("/auth/register", json={"username": "anyone", "password": "correct-horse"})
    assert resp.status_code == 201
    assert resp.json() == {"username": "anyone"}


def test_register_rejects_a_duplicate_username(unauthenticated_client, open_registration):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    unauthenticated_client.post("/auth/logout")
    resp = unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "another-password"})
    assert resp.status_code == 409


def test_fresh_registration_gets_its_own_seeded_categories(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    categories = unauthenticated_client.get("/categories").json()
    assert len(categories) == 23
    assert any(c["name"] == "Food & Dining" for c in categories)


def test_second_user_gets_their_own_empty_dataset(unauthenticated_client, open_registration):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    unauthenticated_client.post("/accounts", json={"name": "Moses's account", "bank": "CRDB"})
    unauthenticated_client.post("/auth/logout")

    unauthenticated_client.post("/auth/register", json={"username": "second", "password": "correct-horse"})
    resp = unauthenticated_client.get("/accounts")
    assert resp.status_code == 200
    assert resp.json() == []

    # Second user's own categories exist and are separate rows from moses's.
    second_categories = {c["id"] for c in unauthenticated_client.get("/categories").json()}

    unauthenticated_client.post("/auth/logout")
    unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "correct-horse"})
    moses_categories = {c["id"] for c in unauthenticated_client.get("/categories").json()}
    moses_accounts = unauthenticated_client.get("/accounts").json()

    assert second_categories.isdisjoint(moses_categories)
    assert len(moses_accounts) == 1
    assert moses_accounts[0]["name"] == "Moses's account"


def test_login_succeeds_with_correct_credentials(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "correct-horse"})
    assert resp.status_code == 200
    assert resp.json() == {"username": "moses"}


def test_login_rejects_wrong_password(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "wrong-password"})
    assert resp.status_code == 401


def test_login_rejects_unknown_username(unauthenticated_client):
    resp = unauthenticated_client.post("/auth/login", json={"username": "ghost", "password": "whatever1"})
    assert resp.status_code == 401


def test_me_requires_authentication(unauthenticated_client):
    resp = unauthenticated_client.get("/auth/me")
    assert resp.status_code == 401


def test_me_returns_username_once_logged_in(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.get("/auth/me")
    assert resp.status_code == 200
    assert resp.json() == {"username": "moses"}


def test_logout_revokes_the_session(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    assert unauthenticated_client.get("/auth/me").status_code == 200

    resp = unauthenticated_client.post("/auth/logout")
    assert resp.status_code == 200

    assert unauthenticated_client.get("/auth/me").status_code == 401


def test_protected_route_401s_without_a_session(unauthenticated_client):
    resp = unauthenticated_client.get("/accounts")
    assert resp.status_code == 401


def test_protected_route_works_once_logged_in(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.get("/accounts")
    assert resp.status_code == 200


def test_repeated_failed_logins_lock_the_account(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    unauthenticated_client.post("/auth/logout")

    for _ in range(5):
        resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "wrong"})
        assert resp.status_code == 401

    # 6th attempt (even with the correct password) is now locked out, with
    # the same response as a wrong password so lockout reveals nothing.
    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "correct-horse"})
    assert resp.status_code == 401
    assert "session_token" not in resp.cookies


def test_successful_login_resets_the_failed_attempt_counter(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    unauthenticated_client.post("/auth/logout")

    for _ in range(3):
        unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "wrong"})

    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "correct-horse"})
    assert resp.status_code == 200

    # Counter reset — three more wrong attempts alone shouldn't lock it.
    for _ in range(3):
        resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "wrong"})
        assert resp.status_code == 401


def test_change_password_requires_correct_current_password(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.post(
        "/auth/change-password",
        json={"current_password": "wrong", "new_password": "new-password-123"},
    )
    assert resp.status_code == 401


def test_change_password_rejects_short_new_password(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.post(
        "/auth/change-password",
        json={"current_password": "correct-horse", "new_password": "short"},
    )
    assert resp.status_code == 422


def test_change_password_succeeds_and_new_password_works(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    resp = unauthenticated_client.post(
        "/auth/change-password",
        json={"current_password": "correct-horse", "new_password": "new-password-123"},
    )
    assert resp.status_code == 200

    unauthenticated_client.post("/auth/logout")
    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "new-password-123"})
    assert resp.status_code == 200


def test_login_is_rate_limited_per_ip(unauthenticated_client):
    unauthenticated_client.post("/auth/register", json={"username": "moses", "password": "correct-horse"})
    unauthenticated_client.post("/auth/logout")

    # First 10 requests in the window go through to the normal auth logic
    # (account lockout kicks in partway through and starts returning 423
    # instead of 401 — either is fine here, this test is about the 11th
    # request getting rate-limited, not about lockout behaviour).
    for _ in range(10):
        resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "wrong"})
        assert resp.status_code in (401, 423)

    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "wrong"})
    assert resp.status_code == 429


def test_register_is_rate_limited_per_ip(unauthenticated_client, open_registration):
    for i in range(5):
        resp = unauthenticated_client.post("/auth/register", json={"username": f"user{i}", "password": "correct-horse"})
        assert resp.status_code == 201

    resp = unauthenticated_client.post("/auth/register", json={"username": "user5", "password": "correct-horse"})
    assert resp.status_code == 429


# ── Sign-up policy (REGISTRATION_MODE) ────────────────────────────────────────

def _register(c, username, password="correct-horse", **extra):
    return c.post("/auth/register", json={"username": username, "password": password, **extra})


def test_signup_closes_after_the_first_account_by_default(unauthenticated_client):
    assert _register(unauthenticated_client, "moses").status_code == 201
    unauthenticated_client.post("/auth/logout")
    resp = _register(unauthenticated_client, "stranger")
    assert resp.status_code == 403
    assert unauthenticated_client.get("/auth/status").json()["registration"] == "closed"


def test_invite_mode_requires_the_right_code(unauthenticated_client, monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "invite")
    monkeypatch.setenv("REGISTRATION_INVITE_CODE", "family-code-2026")
    _register(unauthenticated_client, "moses")
    unauthenticated_client.post("/auth/logout")

    assert unauthenticated_client.get("/auth/status").json()["registration"] == "invite"
    assert _register(unauthenticated_client, "guest").status_code == 403
    assert _register(unauthenticated_client, "guest", invite_code="wrong-code-0000").status_code == 403
    assert _register(unauthenticated_client, "guest", invite_code="family-code-2026").status_code == 201


def test_invite_mode_with_a_short_code_stays_closed(unauthenticated_client, monkeypatch):
    monkeypatch.setenv("REGISTRATION_MODE", "invite")
    monkeypatch.setenv("REGISTRATION_INVITE_CODE", "abc")
    _register(unauthenticated_client, "moses")
    unauthenticated_client.post("/auth/logout")
    assert unauthenticated_client.get("/auth/status").json()["registration"] == "closed"
    assert _register(unauthenticated_client, "guest", invite_code="abc").status_code == 403


def test_open_mode_still_allows_anyone(unauthenticated_client, open_registration):
    _register(unauthenticated_client, "moses")
    unauthenticated_client.post("/auth/logout")
    assert _register(unauthenticated_client, "anyone").status_code == 201


# ── Passwords ─────────────────────────────────────────────────────────────────

def test_register_rejects_a_password_over_72_bytes(unauthenticated_client):
    assert _register(unauthenticated_client, "moses", password="é" * 40).status_code == 422   # 80 bytes


def test_login_with_an_overlong_password_is_a_normal_failure(unauthenticated_client):
    _register(unauthenticated_client, "moses")
    unauthenticated_client.post("/auth/logout")
    resp = unauthenticated_client.post("/auth/login", json={"username": "moses", "password": "x" * 200})
    assert resp.status_code == 401


def test_change_password_rejects_a_new_password_over_72_bytes(unauthenticated_client):
    _register(unauthenticated_client, "moses")
    resp = unauthenticated_client.post(
        "/auth/change-password", json={"current_password": "correct-horse", "new_password": "a" * 73},
    )
    assert resp.status_code == 422


def test_change_password_signs_out_other_sessions_but_keeps_this_one(db_session, unauthenticated_client):
    from fastapi.testclient import TestClient
    from app.main import app

    _register(unauthenticated_client, "moses")
    other_device = TestClient(app, base_url="https://testserver")
    assert other_device.post("/auth/login", json={"username": "moses", "password": "correct-horse"}).status_code == 200
    assert other_device.get("/auth/me").status_code == 200

    resp = unauthenticated_client.post(
        "/auth/change-password", json={"current_password": "correct-horse", "new_password": "new-password-123"},
    )
    assert resp.status_code == 200
    assert other_device.get("/auth/me").status_code == 401
    assert unauthenticated_client.get("/auth/me").status_code == 200


# ── Lockout and username enumeration ──────────────────────────────────────────

def _login(c, username, password, ip="203.0.113.10"):
    return c.post("/auth/login", json={"username": username, "password": password}, headers={"x-forwarded-for": ip})


def test_lockout_is_per_username_and_ip(unauthenticated_client):
    _register(unauthenticated_client, "moses")
    unauthenticated_client.post("/auth/logout")

    for _ in range(5):
        assert _login(unauthenticated_client, "moses", "wrong", ip="203.0.113.66").status_code == 401
    # The attacker's IP is locked even with the right password...
    assert _login(unauthenticated_client, "moses", "correct-horse", ip="203.0.113.66").status_code == 401
    # ...but the real user on another network can still sign in.
    assert _login(unauthenticated_client, "moses", "correct-horse", ip="198.51.100.7").status_code == 200


def test_failed_login_responses_do_not_reveal_which_usernames_exist(unauthenticated_client):
    _register(unauthenticated_client, "moses")
    unauthenticated_client.post("/auth/logout")

    wrong_password = _login(unauthenticated_client, "moses", "wrong-password")
    unknown_user = _login(unauthenticated_client, "ghost", "wrong-password")
    for _ in range(5):
        _login(unauthenticated_client, "moses", "wrong-password", ip="203.0.113.99")
    locked = _login(unauthenticated_client, "moses", "correct-horse", ip="203.0.113.99")

    assert wrong_password.status_code == unknown_user.status_code == locked.status_code == 401
    assert wrong_password.json() == unknown_user.json() == locked.json()


# ── Session cookie ────────────────────────────────────────────────────────────

def test_session_cookie_is_secure_httponly_and_samesite_by_default(unauthenticated_client):
    resp = _register(unauthenticated_client, "moses")
    cookie = resp.headers["set-cookie"].lower()
    assert "secure" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie


def test_session_cookie_is_not_sent_back_over_plain_http(db_session, unauthenticated_client):
    from fastapi.testclient import TestClient
    from app.main import app

    plain = TestClient(app, base_url="http://testserver")
    assert plain.post("/auth/register", json={"username": "moses", "password": "correct-horse"}).status_code == 201
    assert plain.get("/auth/me").status_code == 401
