# LinkedIn draft

I built CrawlMind to explore how a scraping job can keep working after a website changes.

It started as a FastAPI scraper and grew into a self-hosted workspace with immutable job versions, a Celery execution pipeline, a visual workflow editor and a recovery approval flow. My favorite demo starts with a catalog priced at 799, changes the price to 679, and shows the workflow choosing the alert branch based on the actual observation.

The hardest parts were less visible in the UI. Workers can receive a task again, a previous attempt can come back after its lease expires, and an apparently valid selector can select the wrong field. PostgreSQL fencing and independently validated evidence gave those failure modes explicit behavior.

On the six held-out selector-recovery fixtures, exact record match moved from 37.5% to 87.5%. Those are controlled results. In the earlier live Ollama recovery trial, none of the model's three suggestions passed validation. Local inference remains optional.

I’m preparing the project as an open-source engineering portfolio. The demos run locally with reproducible fixture data, including the recovery, price-monitoring and worker-interruption scenarios.

Muhammad Zunair
