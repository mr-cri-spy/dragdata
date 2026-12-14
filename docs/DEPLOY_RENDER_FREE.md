# Free public demo deployment (Render)

This deployment target is intended for a **synthetic-data-only technical demonstration**.

## Cost guardrails

- Select the **Free** web-service instance. Do not select a paid instance.
- Do not add a paid database, persistent disk, background worker, or other paid service.
- Do not upgrade the workspace or service.
- Do not enter a payment method for this demo if the account allows deployment without one.
- Render currently documents free web services with 512 MB RAM, 750 free instance-hours per workspace/month, and spin-down after 15 minutes without inbound traffic. A sleeping service can take about a minute to wake.
- Render also documents included bandwidth and build-pipeline allowances. Excess outbound bandwidth may incur charges. Therefore, **a $0 bill cannot be guaranteed if a payment method is attached and usage exceeds included limits**. Keep the service low-traffic and monitor usage. If strict zero-charge protection is required, do not attach a payment method.

Official limits: https://render.com/docs/free

## Deploy

1. Sign in to Render and connect the GitHub repository `mr-cri-spy/dragdata`.
2. Choose **New → Blueprint** and select this repository.
3. Render reads the root `render.yaml`. Confirm the service plan is **Free** before creating it.
4. Confirm there are no paid add-ons, persistent disks, databases, or workers.
5. Deploy the service. The first visit may take about a minute after idle spin-down.
6. Verify:
   - `/health`
   - `/docs`
   - `/v2/years`
   - `/v2/calculate/synthetic?tax_year=2025`
   - `/v2/demo/correction-replay`

## Data and security boundary

- The app is public and unauthenticated. It must contain synthetic and public IRS information only.
- Never upload private taxpayer PDFs, extracted taxpayer values, credentials, or private manifests.
- The service uses ephemeral local storage and has no durable evidence database.
- This is a technical demonstrator, not production tax software or a filing service.

## Rollback / stop

In the Render dashboard, suspend or delete the free web service. Do not upgrade it to keep it awake.
