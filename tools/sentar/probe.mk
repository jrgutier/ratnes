# Load after the root Makefile to use precisely the same library and crate graph.
# This optional runtime observer is outside the proof boundary.
.PHONY: sentar-probe
sentar-probe:
	$(build) --crate-name sentar_probe --output "$(SENTAR_PROBE)" $(library) $(crates) \
		sentar_probe=tools/sentar/probe.rt,core,std,cart,cpu,nes,quick,exact,lift
