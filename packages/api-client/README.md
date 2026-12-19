# CrowdGuard API client

`src/generated.ts` is generated from the live FastAPI OpenAPI schema. Regenerate it after changing an API route or contract:

```powershell
python packages/api-client/generate.py
```

Check for drift with:

```powershell
python packages/api-client/generate.py --check
```

The repository API test suite calls the same check, so CI running pytest fails when the generated contracts are stale. `CrowdGuardApiClient` provides a small fetch wrapper; the React application can build feature-specific calls on top of the generated `paths` and `components.schemas` types.
