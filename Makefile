.PHONY: seed test

seed:
	docker compose up -d db kit
	docker compose run --rm api python -m app.seed

test:
	docker compose up -d db kit
	docker compose run --rm api pytest -q /srv/tests
