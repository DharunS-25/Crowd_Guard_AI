from crowdguard_api.main import create_app


def test_blank_s3_endpoint_uses_regional_aws_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("CROWDGUARD_S3_BUCKET", "test-crowdguard-media")
    monkeypatch.setenv("CROWDGUARD_S3_ENDPOINT_URL", "")
    monkeypatch.setenv("AWS_REGION", "ap-southeast-2")
    monkeypatch.setenv("CROWDGUARD_DATABASE_PATH", str(tmp_path / "api.sqlite3"))
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-access-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret-key")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")

    app = create_app()

    assert app.state.object_store.bucket == "test-crowdguard-media"
    assert app.state.object_store.client.meta.endpoint_url == "https://s3.ap-southeast-2.amazonaws.com"
