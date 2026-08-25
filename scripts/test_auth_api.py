import asyncio
from pathlib import Path
import sys
from unittest.mock import patch

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from starlette.testclient import TestClient
from app.main import app
from app.config import settings
from scripts.apply_schema import main as apply_schema_main


def run_tests():
    # Ensure DB schema and admin user are present
    asyncio.run(apply_schema_main())

    with TestClient(app) as client:
        print("\n--- 1. Testing Unauthenticated Access ---", flush=True)
        resp = client.get("/auth/me")
        print(f"GET /auth/me without token: status={resp.status_code}", flush=True)
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"

        resp = client.get("/documents")
        print(f"GET /documents without token: status={resp.status_code}", flush=True)
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"

        resp = client.post("/documents/clear")
        print(f"POST /documents/clear without token: status={resp.status_code}", flush=True)
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"

        resp = client.post("/query", json={"question": "hello"})
        print(f"POST /query without token: status={resp.status_code}", flush=True)
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"

        print("\n--- 2. Testing Login with Invalid Credentials ---", flush=True)
        resp = client.post("/auth/login", json={"username": settings.admin_username, "password": "wrongpassword"})
        print(f"POST /auth/login with wrong password: status={resp.status_code}, detail={resp.json().get('detail')}", flush=True)
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"

        resp = client.post("/auth/login", json={"username": "nonexistent_user", "password": "any"})
        print(f"POST /auth/login with unknown user: status={resp.status_code}, detail={resp.json().get('detail')}", flush=True)
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"

        print("\n--- 3. Testing Login with Correct Credentials ---", flush=True)
        resp = client.post("/auth/login", json={"username": settings.admin_username, "password": settings.admin_password})
        print(f"POST /auth/login with valid credentials: status={resp.status_code}, body={resp.text}", flush=True)
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
        token_data = resp.json()
        assert "access_token" in token_data
        token = token_data["access_token"]
        print(f"Successfully received JWT token: {token[:20]}...", flush=True)

        print("\n--- 4. Testing Protected Endpoints with Bearer Token ---", flush=True)
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.get("/auth/me", headers=headers)
        print(f"GET /auth/me with Bearer token: status={resp.status_code}, user={resp.json()}", flush=True)
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert resp.json()["username"] == settings.admin_username

        resp = client.get("/documents", headers=headers)
        print(f"GET /documents with Bearer token: status={resp.status_code}, docs count={len(resp.json())}", flush=True)
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"

        print("\n--- 5. Testing Upload & Document File with Query Token ---", flush=True)
        csv_content = b"id,product_name,category\n1,Alpha Widget,Hardware\n2,Beta Gadget,Electronics\n"
        with patch("app.api.documents.ingest_document"):
            upload_resp = client.post(
                "/documents",
                headers=headers,
                files={"file": ("test_items.csv", csv_content, "text/csv")},
            )
        print(f"POST /documents with token: status={upload_resp.status_code}, data={upload_resp.json()}", flush=True)
        assert upload_resp.status_code == 202, f"Expected 202, got {upload_resp.status_code}"
        doc_id = upload_resp.json()["id"]

        # Test viewing file with token in query param
        file_resp = client.get(f"/documents/{doc_id}/file?token={token}")
        print(f"GET /documents/{doc_id}/file?token=...: status={file_resp.status_code}")
        assert file_resp.status_code == 200, f"Expected 200, got {file_resp.status_code}"
        assert file_resp.content == csv_content

        # Test viewing file without token (should fail 401)
        file_unauth = client.get(f"/documents/{doc_id}/file")
        print(f"GET /documents/{doc_id}/file without token: status={file_unauth.status_code}")
        assert file_unauth.status_code == 401, f"Expected 401, got {file_unauth.status_code}"

        # Test deleting document with token
        del_resp = client.delete(f"/documents/{doc_id}", headers=headers)
        print(f"DELETE /documents/{doc_id} with token: status={del_resp.status_code}")
        assert del_resp.status_code == 204, f"Expected 204, got {del_resp.status_code}"

        print("\nAll auth & endpoint integration tests passed successfully!")


if __name__ == "__main__":
    run_tests()

