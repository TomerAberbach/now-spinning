from record_keeper.identify.acrcloud import build_signature, parse_response


def test_signature_matches_precomputed_hmac():
    # Independently computed: base64(HMAC-SHA1("POST\n/v1/identify\ntest_key\n
    # audio\n1\n1700000000", "test_secret")).
    expected = "J+NymOC5ws+MG/Y3eey+bTchzOo="
    assert build_signature("test_key", "test_secret", "1700000000") == expected


def test_signature_is_stable_for_fixed_inputs():
    a = build_signature("k", "s", "1234567890")
    b = build_signature("k", "s", "1234567890")
    assert a == b


def test_parse_response_success():
    payload = {
        "status": {"code": 0, "msg": "Success"},
        "metadata": {
            "music": [
                {
                    "title": "Test Track",
                    "artists": [{"name": "Test Artist"}],
                    "album": {"name": "Test Album"},
                    "acrid": "abc123",
                    "duration_ms": 222000,
                    "play_offset_ms": 45000,
                    "score": 93,
                    "external_metadata": {
                        "spotify": {"track": {"id": "spid"}},
                    },
                }
            ]
        },
    }
    ident = parse_response(payload)
    assert ident is not None
    assert ident.title == "Test Track"
    assert ident.artist == "Test Artist"
    assert ident.acrid == "abc123"
    assert ident.play_offset_ms == 45000
    assert ident.score == 93
    assert ident.external["spotify"] == "https://open.spotify.com/track/spid"


def test_parse_response_no_result():
    assert parse_response({"status": {"code": 1001, "msg": "No result"}}) is None


def test_parse_response_empty_music():
    payload = {"status": {"code": 0}, "metadata": {"music": []}}
    assert parse_response(payload) is None
