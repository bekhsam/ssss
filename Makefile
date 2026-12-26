.PHONY: build test dev clean deploy start

build:
	npm run build

dev:
	npm run dev

test:
	npm run test

clean:
	rm -rf dist target node_modules

deploy:
	bash scripts/deploy.sh

start:
	npm start
