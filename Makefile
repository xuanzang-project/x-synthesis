ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
BUILD_DIR ?= $(ROOT)/build
PREFIX ?= $(BUILD_DIR)/install
JOBS ?= $(shell getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
PYTHON ?= python3
CMAKE ?= cmake
MAKE ?= make

RTL ?= examples/alu8.v
TOP ?= alu8
MAP_LIBERTY ?= synthesis/yosys/tests/abc_new/openroad/cm_test_cells.lib
LIBERTY ?= $(BUILD_DIR)/fixtures/minimal_timing.lib
BACKEND ?= xabc
SCENARIOS ?= orchestration/corner_manager/scenarios.json
FRONTEND ?= slang
WORKERS ?= 4
MAP_LIBERTIES ?= $(MAP_LIBERTY)
SWEEP_OUT ?= $(BUILD_DIR)/results/$(TOP)-sweep
SWEEP_CSV ?= $(SWEEP_OUT)/liberty_sweep.csv

.PHONY: help check-deps build build-yosys build-slang build-xabc build-xsta \
	build-verification fixture-lib fixture-corners test synthesis synthesis-sweep xai-status xai-baseline xai-optimize xai-studio mcmm report verify lint simulate formal clean

help:
	@printf '%s\n' \
	  'Xuanzang v0.1 targets:' \
	  '  make check-deps       Check build prerequisites and discover tools' \
	  '  make build            Build source tools into build/ (no source installs)' \
	  '  make build-yosys      Build and locally install Yosys' \
	  '  make build-slang      Build the Yosys-Slang plugin after Yosys' \
	  '  make build-xabc       Build XABC' \
	  '  make build-xsta       Build XSTA' \
	  '  make build-verification Build Verilator and install SymbiYosys locally' \
	  '  make test             Run unit and available integration tests' \
	  '  make synthesis       Run one backend; set MAP_LIBERTY, LIBERTY, RTL, TOP, BACKEND' \
	  '  make synthesis-sweep Map each MAP_LIBERTIES file and write a CSV summary' \
	  '  make xai-status       Show XAI tool and experiment database status' \
	  '  make xai-baseline     Run the ALU8 smoke baseline through XAI' \
	  '  make xai-optimize     Run ALU8 smoke optimization through XAI' \
	  '  make xai-studio       Run the local XAI Studio web application' \
	  '  make mcmm            Map once and time all configured scenarios; set SCENARIOS' \
	  '  make verify          Run Verilator lint/simulation and SBY proof' \
	  '  make report          Aggregate build/results/*/report.json' \
	  '  make clean           Remove only the root build/ directory' \
	  '' \
	  'Overrides: JOBS, BUILD_DIR, PREFIX, YOSYS, VERILATOR, SBY, XABC, XSTA'

check-deps:
	@$(PYTHON) orchestration/flow_manager/tool_config.py check-deps

build: build-yosys build-slang build-xabc build-xsta build-verification

build-yosys:
	@command -v $(CMAKE) >/dev/null 2>&1 || { echo "CMake is required to build Yosys (set CMAKE=/path/to/cmake)." >&2; exit 2; }
	@mkdir -p "$(BUILD_DIR)/yosys"
	$(CMAKE) -S synthesis/yosys -B "$(BUILD_DIR)/yosys" \
		-DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$(PREFIX)"
	$(CMAKE) --build "$(BUILD_DIR)/yosys" --parallel "$(JOBS)"
	$(CMAKE) --install "$(BUILD_DIR)/yosys"

build-slang: build-yosys
	@command -v $(CMAKE) >/dev/null 2>&1 || { echo "CMake is required to build Yosys-Slang." >&2; exit 2; }
	@mkdir -p "$(BUILD_DIR)/slang"
	$(CMAKE) -S synthesis/yosys-slang -B "$(BUILD_DIR)/slang" \
		-DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$(PREFIX)" \
		-DYOSYS_CONFIG="$(PREFIX)/bin/yosys-config"
	$(CMAKE) --build "$(BUILD_DIR)/slang" --parallel "$(JOBS)"
	$(CMAKE) --install "$(BUILD_DIR)/slang"
	YOSYS="$(PREFIX)/bin/yosys" YOSYS_SLANG_PLUGIN="$(PREFIX)/share/yosys/plugins/slang.so" \
		$(PYTHON) orchestration/flow_manager/tool_config.py check-slang

build-xabc:
	@command -v $(CMAKE) >/dev/null 2>&1 || { echo "CMake is required to build XABC." >&2; exit 2; }
	@mkdir -p "$(BUILD_DIR)/xabc"
	$(CMAKE) -S synthesis/xabc -B "$(BUILD_DIR)/xabc" \
		-DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$(PREFIX)"
	$(CMAKE) --build "$(BUILD_DIR)/xabc" --parallel "$(JOBS)"
	$(CMAKE) --install "$(BUILD_DIR)/xabc"

build-xsta:
	@command -v $(CMAKE) >/dev/null 2>&1 || { echo "CMake is required to build XSTA." >&2; exit 2; }
	@mkdir -p "$(BUILD_DIR)/xsta"
	$(CMAKE) -S synthesis/xsta -B "$(BUILD_DIR)/xsta" \
		-DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$(PREFIX)"
	$(CMAKE) --build "$(BUILD_DIR)/xsta" --parallel "$(JOBS)"
	$(CMAKE) --install "$(BUILD_DIR)/xsta"

build-verification: build-yosys
	@command -v autoconf >/dev/null 2>&1 || { echo "autoconf is required to build Verilator from source." >&2; exit 2; }
	@$(PYTHON) -c 'import click' >/dev/null 2>&1 || { echo "Python package click is required to install SymbiYosys from source." >&2; exit 2; }
	@mkdir -p "$(BUILD_DIR)/verilator"
	cd verification/verilator && autoconf -o "$(BUILD_DIR)/verilator/configure" configure.ac
	cd "$(BUILD_DIR)/verilator" && ./configure --srcdir="$(ROOT)/verification/verilator" \
		--prefix="$(PREFIX)"
	$(MAKE) -C "$(BUILD_DIR)/verilator" -j"$(JOBS)"
	$(MAKE) -C "$(BUILD_DIR)/verilator" install
	$(MAKE) -C verification/symbiyosys install PREFIX="$(PREFIX)"

fixture-lib:
	@mkdir -p "$(dir $(LIBERTY))"
	$(PYTHON) tests/fixtures/generate_minimal_liberty.py --output "$(LIBERTY)"

fixture-corners:
	@mkdir -p "$(BUILD_DIR)/fixtures"
	$(PYTHON) tests/fixtures/generate_minimal_liberty.py --output "$(BUILD_DIR)/fixtures/ss.lib" \
		--library-name xuanzang_ss --process 1.2 --voltage 0.9 --temperature 125
	$(PYTHON) tests/fixtures/generate_minimal_liberty.py --output "$(BUILD_DIR)/fixtures/tt.lib" \
		--library-name xuanzang_tt --process 1.0 --voltage 1.0 --temperature 25
	$(PYTHON) tests/fixtures/generate_minimal_liberty.py --output "$(BUILD_DIR)/fixtures/ff.lib" \
		--library-name xuanzang_ff --process 0.8 --voltage 1.1 --temperature -40

test: fixture-lib
	$(PYTHON) -m unittest discover -s tests -v

verify:
	$(PYTHON) orchestration/flow_manager/verify.py all \
		--out "$(BUILD_DIR)/results/verification"

lint:
	$(PYTHON) orchestration/flow_manager/verify.py lint \
		--out "$(BUILD_DIR)/results/lint"

simulate:
	$(PYTHON) orchestration/flow_manager/verify.py simulate \
		--out "$(BUILD_DIR)/results/simulation"

formal:
	$(PYTHON) orchestration/flow_manager/verify.py formal \
		--out "$(BUILD_DIR)/results/formal"

synthesis: fixture-lib
	$(PYTHON) orchestration/flow_manager/flow.py run \
		--rtl "$(RTL)" --top "$(TOP)" --map-liberty "$(MAP_LIBERTY)" --liberty "$(LIBERTY)" \
		--backend "$(BACKEND)" --frontend "$(FRONTEND)" --workers "$(WORKERS)" \
		--out "$(BUILD_DIR)/results/$(TOP)"

synthesis-sweep: fixture-lib
	$(PYTHON) orchestration/flow_manager/flow.py sweep \
		--rtl "$(RTL)" --top "$(TOP)" \
		$(foreach path,$(MAP_LIBERTIES),--map-liberty "$(path)") \
		--liberty "$(LIBERTY)" --backend "$(BACKEND)" --frontend "$(FRONTEND)" \
		--workers "$(WORKERS)" --out "$(SWEEP_OUT)" --csv-output "$(SWEEP_CSV)"

xai-status:
	PYTHONPATH="$(ROOT)" $(PYTHON) -m xai status

xai-baseline: fixture-lib
	PYTHONPATH="$(ROOT)" $(PYTHON) -m xai baseline

xai-optimize: fixture-lib
	PYTHONPATH="$(ROOT)" $(PYTHON) -m xai optimize

xai-studio:
	PYTHONPATH="$(ROOT)" $(PYTHON) -m xai.studio

mcmm: fixture-corners
	$(PYTHON) orchestration/corner_manager/manager.py run \
		--config "$(SCENARIOS)" --rtl "$(RTL)" --top "$(TOP)" \
		--frontend "$(FRONTEND)" --build-dir "$(BUILD_DIR)" \
		--out "$(BUILD_DIR)/results/mcmm"

report:
	$(PYTHON) orchestration/report_aggregator/aggregate.py \
		--input "$(BUILD_DIR)/results" --output "$(BUILD_DIR)/report.json"

clean:
	rm -rf "$(BUILD_DIR)"
