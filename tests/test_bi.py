def test_bi_pages_served_with_own_csp(client):
    r = client.get("/bi/tv.html")
    assert r.status_code == 200 and "tv.js" in r.text
    csp = r.headers["content-security-policy"]
    assert "connect-src 'self' https://docs.google.com https://api.open-meteo.com" in csp and "frame-ancestors 'self'" in csp
    assert "x-frame-options" not in r.headers  # o player pode exibir a tela
    assert client.get("/bi/").status_code == 200
    assert client.get("/bi/tv.js").status_code == 200
    assert client.get("/bi", follow_redirects=False).headers["location"] == "/bi/"
