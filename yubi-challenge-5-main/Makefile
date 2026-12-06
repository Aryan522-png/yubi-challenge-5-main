.PHONY: run local test
IMAGE ?= yubi-p5

run:        ## one command: build container and run end-to-end on sample data (~15 s)
	docker build -t $(IMAGE) . && docker run --rm $(IMAGE)

local:      ## same thing without Docker
	PYTHONPATH=src python3 -m yubi_pm

test:       ## full automated suite (unit, edge-case, invariant, stress)
	python3 -m pytest
