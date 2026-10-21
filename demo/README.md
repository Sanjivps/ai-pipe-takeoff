# Demo video

Records the product walkthrough (`out/estimator-demo.mp4`, 1080p, ~80 s) by driving the
real app in headless Chrome. Uses synthetic drawings only — never client sets.

```bash
cd demo && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install
../backend/.venv/bin/python make_demo_set.py            # -> out/Meridian_Music_MEP_Set.pdf
# run a clean backend (empty DATA_DIR) on :8010 and vite on :5174 proxied to it:
#   (cd ../backend && DATA_DIR=/tmp/demo-data .venv/bin/uvicorn app.main:app --port 8010)
#   (cd ../frontend && VITE_API_PROXY=http://127.0.0.1:8010 npx vite --port 5174)
PDF=out/Meridian_Music_MEP_Set.pdf APP=http://127.0.0.1:5174 API=http://127.0.0.1:8010 node record.mjs
```

The script deletes every project on that backend first, so only point it at a demo instance.
Needs Google Chrome and ffmpeg.
