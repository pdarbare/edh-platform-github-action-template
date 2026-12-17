###########################################################################
##
## Makefile to help manage the Python life-cycle
##
## IMPORTANT:
## - due to lack of "pymake" maturity, some targets have been rewritten
##   to be more simple
##
###########################################################################
.PHONY: init clean build 

PY=python

###########################################################################
## python environment and file managment
###########################################################################
# init:
# 	$(PY) -m pip install --upgrade pip
# 	$(PY) -m pip install pandas jinja2
# 	$(PY) -m pip install git+https://github.qualcomm.com/eads-frameworks/eads-schema-mgmt-toolkit@v1.0

init:
	$(PY) -m pip install .

# generate-files:
# 	printf "\n=========================[generate-files $(release) $(user) $(type)]=========================\n"
# 	$(PY) -c "import sys; release = '$(release)'; user = '$(user)'; type = '$(type)'; \
# 	if release.endswith('-SNAPSHOT'): release = release.replace('-SNAPSHOT', ''); \
# 	print('release ..', release); \
# 	$(PY) -m eads.schema_mgmt.toolkit.generate_files -p $(src_path) -r $(release) -u $(user) -t $(type)

generate-files:
	printf "\n=========================[generate-files $(src_root_dir) $(release) $(user) $(type)]=========================\n"
	$(PY) -m eads.schema_mgmt.toolkit.generate_files -src_root_dir $(src_root_dir) -release $(release) -user $(user) -type $(type)

create-dbdirs:
	$(PY) -m eads.schema_mgmt.toolkit.create_dbdirs -src_root_dir $(src_root_dir) -dbservice ${dbservice} -dbname ${dbname} -schema ${schema} -release $(release)