import os
import argparse
import re
import sys
import logging
import configparser
from typing import List, Dict, Tuple
from datetime import datetime

# Configure logging to output INFO level messages to standard output
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Global parser for command-line arguments
parser = argparse.ArgumentParser(
    description="Generate a changelog.xml file for Liquibase based on SQL scripts.",
    formatter_class=argparse.RawTextHelpFormatter
)
parser.add_argument(
    '--repo_name', 
    required=True, 
    help="The name of the repository (root folder)."
)
parser.add_argument(
    '--medallion_layer', 
    required=True, 
    choices=['bronze', 'txn', 'silver', 'gold', 'platinum'],
    help="The data layer (bronze, txn, silver, gold, or platinum)."
)
parser.add_argument(
    '--app_version', 
    help="The application version (format: major.minor.patch, e.g., '1.2.3'). "
         "If not provided, it will be read from APP_VERSION in application.properties."
)
parser.add_argument(
    '--username', 
    required=True, 
    help="The username to be used as the author in the changelog."
)
parser.add_argument(
    '--schema', 
    help="Optional schema name to generate changelog for. "
         "If not provided, changelogs will be generated for all schemas."
)
parser.add_argument(
    '--workflow',
    required=False,
    default='',
    help="The workflow name to include in the changeset ID (e.g. 'patent', 'sales'). "
         "If not provided, it will be omitted from the changeset ID."
)

def validate_version(app_version: str) -> str:
    """
    Validates the app_version format (major.minor.patch) and extracts major.minor.

    Args:
        app_version: The version string to validate (e.g., '1.2.3').

    Returns:
        The major.minor part of the version (e.g., '1.2').

    Raises:
        ValueError: If the version format is invalid.
    """
    normalized_version = app_version.strip()
    normalized_version = normalized_version.removeprefix('v')
    normalized_version = normalized_version.removesuffix('-SNAPSHOT')

    version_pattern = re.compile(r'^(\d+\.\d+)\.\d+$')
    match = version_pattern.match(normalized_version)
    if not match:
        raise ValueError(
            f"Invalid app_version format: '{app_version}'. Expected format is major.minor.patch, optionally with v prefix or -SNAPSHOT suffix (e.g., '1.2.3', 'v1.2.3', '1.2.3-SNAPSHOT')."
        )
    return match.group(1)

def read_app_version(repo_name: str) -> str:
    """
    Read app_version from application.properties file in the repository root.
    
    Args:
        repo_name: The name of the repository (root folder).
        
    Returns:
        The app version string from the properties file or None if file doesn't exist.
        
    Raises:
        KeyError: If APP_VERSION property is not found in the file.
    """
    properties_path = os.path.join(repo_name, 'application.properties')
    
    if not os.path.exists(properties_path):
        logger.warning(f"application.properties file not found at {properties_path}")
        return None
    
    config = configparser.ConfigParser(strict=False)
    # Add a dummy section to make ConfigParser happy with Java properties format
    with open(properties_path, 'r') as f:
        config_string = '[dummy_section]\n' + f.read()
    
    config.read_string(config_string)
    
    try:
        app_version = config.get('dummy_section', 'APP_VERSION')
        logger.info(f"Found APP_VERSION: {app_version}")
        return app_version
    except (configparser.NoOptionError, KeyError):
        raise KeyError("APP_VERSION property not found in application.properties")

# Expected folder structure:
# src/sql/<medallion_layer>/<schema>/<major.minor>/<sql_type>/deploy/<script>.sql
# src/sql/<medallion_layer>/<schema>/<major.minor>/<sql_type>/rollback/<script>.sql
# e.g. src/sql/silver/silver_demand_planning/1.1/ddl/deploy/001_create_table.sql
VALID_SQL_TYPES = {'ddl', 'dml', 'dql', 'dcl'}

def is_valid_folder_structure(path: str, repo_name: str, medallion_layer: str) -> bool:
    """
    Validate that a SQL script path follows the required folder structure:
    <repo_name>/src/sql/<medallion_layer>/<schema>/<major.minor>/<sql_type>/deploy|rollback/<script>.sql

    Args:
        path: Full path to the SQL script file.
        repo_name: The name of the repository (root folder).
        medallion_layer: The data medallion layer (bronze, txn, silver, gold, or platinum).

    Returns:
        True if the path matches the required structure, False otherwise.
    """
    # Normalise separators so the check works on both Windows and Unix
    norm_path = path.replace('\\', '/')
    norm_repo  = repo_name.replace('\\', '/').rstrip('/')

    # Build the expected prefix up to the medallion layer
    expected_prefix = f"{norm_repo}/src/sql/{medallion_layer}/"
    if not norm_path.startswith(expected_prefix):
        return False

    # Strip the known prefix and split the remainder into parts
    remainder = norm_path[len(expected_prefix):]  # e.g. silver_demand_planning/1.1/ddl/deploy/001_create.sql
    parts = remainder.split('/')

    # Required parts (minimum 5 after the prefix):
    #   [0] schema          e.g. silver_demand_planning
    #   [1] major.minor     e.g. 1.1
    #   [2] sql_type        e.g. ddl | dml | dql | dcl
    #   [3] action          e.g. deploy | rollback
    #   [4] script.sql      e.g. 001_create_table.sql
    if len(parts) < 5:
        logger.debug(f"Skipping '{path}': not enough path components (expected at least 5, got {len(parts)})")
        return False

    schema_part     = parts[0]
    version_part    = parts[1]
    sql_type_part   = parts[2].lower()
    action_part     = parts[3].lower()
    script_file     = parts[4]

    # schema must be non-empty
    if not schema_part:
        logger.debug(f"Skipping '{path}': empty schema component")
        return False

    # version must match major.minor pattern (e.g. 1.1, 10.3)
    if not re.match(r'^\d+\.\d+$', version_part):
        logger.debug(f"Skipping '{path}': version component '{version_part}' does not match major.minor pattern")
        return False

    # sql_type must be one of the recognised types
    if sql_type_part not in VALID_SQL_TYPES:
        logger.debug(f"Skipping '{path}': sql_type '{sql_type_part}' is not one of {VALID_SQL_TYPES}")
        return False

    # action must be deploy or rollback
    if action_part not in ('deploy', 'rollback'):
        logger.debug(f"Skipping '{path}': action '{action_part}' is not 'deploy' or 'rollback'")
        return False

    # script file must be a .sql file starting with a number
    if not script_file.endswith('.sql') or not re.match(r'^\d+_', script_file):
        logger.debug(f"Skipping '{path}': script file '{script_file}' does not match expected pattern")
        return False

    return True


def find_sql_scripts(repo_name: str, medallion_layer: str, app_version: str, schema_name: str = None) -> Dict[str, List[Tuple[str, str]]]:
    """
    Find all SQL scripts under the medallion layer that start with a number.
    If schema_name is provided, only return scripts for that schema.
    Only include scripts that match the major.minor version from app_version.
    Only includes scripts that follow the required folder structure:
      src/sql/<medallion_layer>/<schema>/<major.minor>/<sql_type>/deploy|rollback/<script>.sql

    Args:
        repo_name: The name of the repository (root folder).
        medallion_layer: The data medallion layer (bronze, txn, silver, gold, or platinum).
        app_version: The application version (format: major.minor.patch).
        schema_name: Optional schema name to filter scripts by.
        
    Returns:
        A dictionary with 'deploy' and 'rollback' keys, each containing a list of tuples
        with (script_path, script_name) sorted by the number prefix.
    """
    base_path = os.path.join(repo_name, 'src', 'sql', medallion_layer)
    
    if not os.path.exists(base_path):
        logger.warning(f"Path {base_path} does not exist.")
        return {'deploy': [], 'rollback': []}
    
    # Extract major.minor version to filter scripts
    major_minor_version = validate_version(app_version)
    
    deploy_scripts = []
    rollback_scripts = []
    
    # Walk through all directories under the medallion layer
    for root, _, files in os.walk(base_path):
        # If schema_name is provided, check if this directory belongs to that schema
        if schema_name and schema_name not in root.split(os.path.sep):
            continue
        
        # Check if this directory matches the major.minor version
        if major_minor_version not in root:
            continue
            
        for file in files:
            if file.endswith('.sql'):
                # Check if the file starts with a number followed by underscore
                if re.match(r'^\d+_', file):
                    full_path = os.path.join(root, file)

                    # â”€â”€ Strict folder-structure validation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
                    # Only process scripts that follow the required structure:
                    # src/sql/<layer>/<schema>/<major.minor>/<sql_type>/deploy|rollback/<script>.sql
                    if not is_valid_folder_structure(full_path, repo_name, medallion_layer):
                        logger.warning(
                            f"Skipping '{full_path}': does not match required folder structure "
                            f"src/sql/{medallion_layer}/<schema>/<major.minor>/<sql_type>/deploy|rollback/<script>.sql"
                        )
                        continue
                    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
                    
                    # Determine if it's a deploy or rollback script based on the path
                    if os.path.sep + 'deploy' + os.path.sep in full_path:
                        deploy_scripts.append((full_path, file))
                    elif os.path.sep + 'rollback' + os.path.sep in full_path:
                        rollback_scripts.append((full_path, file))
    
    # Group scripts by folder first, then sort by script number within each folder
    # Extract folder path for each script
    for i, (script_path, script_name) in enumerate(deploy_scripts):
        folder_path = os.path.dirname(script_path)
        deploy_scripts[i] = (script_path, script_name, folder_path)
    
    for i, (script_path, script_name) in enumerate(rollback_scripts):
        folder_path = os.path.dirname(script_path)
        rollback_scripts[i] = (script_path, script_name, folder_path)
    
    # Sort deploy scripts by folder path first, then by script number
    deploy_scripts.sort(key=lambda x: (x[2], int(re.match(r'^(\d+)_', x[1]).group(1))))
    
    # Sort rollback scripts by folder path first, then by script number (in reverse order)
    rollback_scripts.sort(key=lambda x: (x[2], -int(re.match(r'^(\d+)_', x[1]).group(1))))
    
    # Remove the folder path from the tuples
    deploy_scripts = [(script_path, script_name) for script_path, script_name, _ in deploy_scripts]
    rollback_scripts = [(script_path, script_name) for script_path, script_name, _ in rollback_scripts]
    
    logger.info(f"Found {len(deploy_scripts)} deploy scripts and {len(rollback_scripts)} rollback scripts")
    
    # Debug print to show the order of scripts after sorting
    logger.info(f"Deploy scripts order: {[script[1] for script in deploy_scripts]}")
    logger.info(f"Rollback scripts order: {[script[1] for script in rollback_scripts]}")
    
    return {
        'deploy': deploy_scripts,
        'rollback': rollback_scripts
    }

def _extract_version_from_changelog(changelog_path: str) -> str:
    """
    Extract the major.minor version recorded in an existing changelog.xml.

    Reads the '<!-- App Version: ... -->' comment written by generate_changelog_xml
    and returns the major.minor portion (e.g. '1.2').

    Args:
        changelog_path: Path to the existing changelog.xml file.

    Returns:
        The major.minor string found in the file, or None if it cannot be determined.
    """
    try:
        with open(changelog_path, 'r') as fh:
            for line in fh:
                match = re.search(r'App Version:\s*(\d+\.\d+)', line)
                if match:
                    # Stored value is always major.minor (e.g. '1.2') — return directly
                    return match.group(1).strip()
    except OSError as exc:
        logger.warning(
            f"Could not read existing changelog '{changelog_path}': {exc}"
        )
    return None


def generate_changelog_xml(repo_name: str, medallion_layer: str, app_version: str, username: str, schema_name: str = None, workflow: str = '') -> tuple:
    """
    Generate a changelog.xml file for Liquibase based on SQL scripts.

    The file is created or recreated when the schema folder and the major.minor
    version derived from ``app_version`` match the existing changelog (if any):

    - No existing changelog.xml          → created fresh.
    - Existing file, version matches      → recreated with the latest scripts.
    - Existing file, version mismatches   → skipped (cross-version protection).
    - Existing file, version unreadable   → skipped (safe default).

    Args:
        repo_name: The name of the repository (root folder).
        medallion_layer: The data medallion layer (bronze, txn, silver, gold, or platinum).
        app_version: The application version.
        username: The username to be used as the author in the changelog.
        schema_name: Optional schema name to filter scripts by.
        workflow: Optional workflow name included in the changeset ID for uniqueness.

    Returns:
        A tuple containing the path to the generated changelog.xml file and the schema name.
        Returns (None, schema_name) if no valid deploy scripts are found or if the
        version check prevents an update.
    """
    # If schema_name is provided, use it to filter scripts
    if schema_name:
        scripts = find_sql_scripts(repo_name, medallion_layer, app_version, schema_name)
    else:
        # If no schema_name is provided, get all scripts and determine schema from the first script
        scripts = find_sql_scripts(repo_name, medallion_layer, app_version)
        
        # Extract schema name from the scripts path
        # The path structure is expected to be: repo_name/src/sql/medallion_layer/schema/...
        schema_name = None
        if scripts['deploy']:
            path_parts = scripts['deploy'][0][0].split(os.path.sep)
            medallion_index = path_parts.index(medallion_layer)
            if len(path_parts) > medallion_index + 1:
                schema_name = path_parts[medallion_index + 1]
        
        if not schema_name:
            raise ValueError("Could not determine schema name from script paths")

    # Extract major_minor version
    major_minor_version = validate_version(app_version)

    # â”€â”€ Guard: skip changelog creation if no valid deploy scripts exist â”€â”€â”€â”€â”€â”€â”€â”€
    # A changelog.xml is only created when at least one SQL script follows the
    # required structure:
    #   src/sql/<layer>/<schema>/<major.minor>/<sql_type>/deploy/<script>.sql
    if not scripts['deploy']:
        logger.warning(
            f"No valid deploy scripts found for schema '{schema_name}' "
            f"(layer: {medallion_layer}, version: {major_minor_version}). "
            f"changelog.xml will NOT be created. "
            f"Ensure scripts follow: "
            f"src/sql/{medallion_layer}/{schema_name}/{major_minor_version}/<sql_type>/deploy/<script>.sql"
        )
        return None, schema_name
    # â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    # -- Guard: SQL script folder version must match app_version major.minor -----
    # Extract the actual major.minor from the first deploy script path:
    #   <repo>/src/sql/<layer>/<schema>/<major.minor>/<sql_type>/deploy/<script>.sql
    # This prevents writing release/3.0/<schema>/changelog.xml when the SQL
    # scripts actually live under <schema>/1.0/... (i.e. app_version mismatch).
    first_script_norm = scripts['deploy'][0][0].replace('\\', '/')
    norm_repo_prefix  = repo_name.replace('\\', '/').rstrip('/')
    base_sql_prefix   = f"{norm_repo_prefix}/src/sql/{medallion_layer}/{schema_name}/"
    if first_script_norm.startswith(base_sql_prefix):
        script_version = first_script_norm[len(base_sql_prefix):].split('/')[0]
    else:
        script_version = None

    if script_version != major_minor_version:
        logger.warning(
            f"Skipping changelog generation for schema '{schema_name}': "
            f"SQL scripts are under version folder '{script_version}' but "
            f"app_version resolves to '{major_minor_version}'. "
            f"The script folder version and app_version major.minor must match. "
            f"Expected scripts under: "
            f"src/sql/{medallion_layer}/{schema_name}/{major_minor_version}/<sql_type>/deploy/<script>.sql"
        )
        return None, schema_name
    # ---------------------------------------------------------------------------

    # Create the changelog directory if it doesn't exist
    # Path: repo_name/src/sql/medallion_layer/release/major_minor_version/schema_name/
    changelog_dir = os.path.join(repo_name, 'src', 'sql', medallion_layer, 'release', major_minor_version, schema_name)
    os.makedirs(changelog_dir, exist_ok=True)

    # Path for the changelog.xml file
    changelog_filename = "changelog.xml"
    changelog_path = os.path.join(changelog_dir, changelog_filename)

    # ── Version-match check: only recreate/create when schema + major.minor match ─
    # If a changelog.xml already exists, read the version recorded inside it.
    #   - version matches current major.minor  → overwrite (recreate) the file ✅
    #   - version does NOT match               → skip to avoid cross-version corruption ⛔
    #   - version unreadable                   → skip (safe default) ⛔
    # If no changelog.xml exists yet           → create it fresh ✅
    if os.path.exists(changelog_path):
        existing_version = _extract_version_from_changelog(changelog_path)
        if existing_version is None:
            logger.warning(
                f"Skipping update of '{changelog_path}': could not determine "
                f"the version recorded in the existing changelog.xml. "
                f"Please verify the file manually before re-running."
            )
            return None, schema_name
        if existing_version != major_minor_version:
            logger.warning(
                f"Skipping update of '{changelog_path}': the existing "
                f"changelog.xml belongs to version '{existing_version}', "
                f"which does not match the current version '{major_minor_version}'. "
                f"The file will NOT be updated to prevent cross-version corruption."
            )
            return None, schema_name
        # Versions match — recreate the file with the latest scripts
        logger.info(
            f"Existing changelog.xml at '{changelog_path}' matches version "
            f"'{major_minor_version}' — recreating with latest scripts."
        )
    else:
        logger.info(
            f"No existing changelog.xml found at '{changelog_path}' — "
            f"creating new file for version '{major_minor_version}'."
        )
    # ─────────────────────────────────────────────────────────────────────────────

    # Generate the XML content
    with open(changelog_path, 'w') as f:
        # Write XML header
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<databaseChangeLog\n')
        f.write('    xmlns="http://www.liquibase.org/xml/ns/dbchangelog"\n')
        f.write('    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n')
        f.write('    xmlns:ext="http://www.liquibase.org/xml/ns/dbchangelog-ext"\n')
        f.write('    xsi:schemaLocation="http://www.liquibase.org/xml/ns/dbchangelog http://www.liquibase.org/xml/ns/dbchangelog/dbchangelog-3.8.xsd\n')
        f.write('    http://www.liquibase.org/xml/ns/dbchangelog-ext http://www.liquibase.org/xml/ns/dbchangelog/dbchangelog-ext.xsd">\n\n')

        # Add a header comment
        current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        f.write(f'    <!-- Generated by generate_changelog.py through Jenkins CI process -->\n')
        f.write(f'    <!-- App Version: {major_minor_version} -->\n')
        f.write(f'    <!-- Medallion Layer: {medallion_layer} -->\n')
        if workflow:
            f.write(f'    <!-- Workflow: {workflow} -->\n')
        f.write('\n')
        
        # Process deploy scripts
        for i, (script_path, script_name) in enumerate(scripts['deploy']):
            # Extract the relative path from the repo root
            rel_path = os.path.relpath(script_path, repo_name)
            
            # Extract the script number for ordering
            script_num = re.match(r'^(\d+)_', script_name).group(1)
            
            # Extract the folder path to make the ID unique across folders
            # Get the path relative to the schema directory
            rel_script_path = os.path.relpath(script_path, os.path.join(repo_name, 'src', 'sql', medallion_layer, schema_name))
            
            # Extract the folder path (excluding the filename and version directory)
            folder_path = os.path.dirname(rel_script_path)
            if folder_path.startswith(major_minor_version):
                folder_path = folder_path[len(major_minor_version):].strip(os.path.sep)
            
            # Normalize the folder path to ensure consistent hashing across different platforms/OS
            # 1. Replace backslashes with forward slashes (Windows vs Unix)
            # 2. Remove any trailing slashes
            # 3. Convert to lowercase (for case-insensitive file systems like Windows)
            # 4. Split and rejoin to handle different path separator styles
            normalized_path = folder_path.replace('\\', '/').rstrip('/').lower()
            # Split by path separator and filter out empty components
            path_parts = [part for part in normalized_path.split('/') if part]
            # Rejoin with standard forward slashes
            normalized_path = '/'.join(path_parts)
            
            # Extract the folder structure components
            path_components = normalized_path.split('/')
            
            # Check for standard SQL folder types first (these are constant)
            if 'dcl' in path_components:
                folder_type = '100'
            elif 'ddl' in path_components:
                folder_type = '200'
            elif 'dml' in path_components:
                folder_type = '300'
            elif 'dql' in path_components:
                folder_type = '400'
            else:
                folder_type = '500'  # Other folder type
            
            # For the specific subfolder under the SQL type, create a consistent ID
            # Find the index of the SQL type folder (dcl, ddl, dml, dql)
            sql_type_index = -1
            for i, component in enumerate(path_components):
                if component in ['dcl', 'ddl', 'dml', 'dql']:
                    sql_type_index = i
                    break
            
            # Get the subfolder name (if it exists)
            subfolder = ""
            if sql_type_index >= 0 and sql_type_index + 1 < len(path_components):
                subfolder = path_components[sql_type_index + 1]
            
            # Create a consistent hash for the subfolder
            if subfolder:
                # Use a simple hash function that will be consistent across runs
                subfolder_hash = sum(ord(c) for c in subfolder) % 1000
                subfolder_id = str(subfolder_hash).zfill(3)
            else:
                subfolder_id = "000"

            # Combine folder type and subfolder ID for a consistent, unique identifier
            folder_hash = f"{folder_type}_{subfolder_id}"

            # Create an ID for the changeset that is unique and consistent
            # Format: workflow_schema_major.minor_folder-hash_script-number (workflow prefix if provided)
            # e.g. patent_silver_demand_planning_1.2_200_000_01  or  silver_demand_planning_1.2_200_000_01 (no workflow)
            if workflow:
                changeset_id = f"{workflow}_{schema_name}_{major_minor_version}_{folder_hash}_{script_num}"
            else:
                changeset_id = f"{schema_name}_{major_minor_version}_{folder_hash}_{script_num}"
            
            # Log the mapping for debugging
            logger.debug(f"Mapped path '{folder_path}' to changeset ID '{changeset_id}'")
            
            # Convert Windows backslashes to Unix forward slashes for path compatibility
            unix_path = rel_path.replace('\\', '/')
            
            f.write(f'    <changeSet id="{changeset_id}" author="{username}" runOnChange="false" runAlways="false">\n')
            f.write(f'        <!-- validCheckSum ANY ensures this changeset is skipped if already executed, even if the SQL file is modified -->\n')
            f.write(f'        <validCheckSum>ANY</validCheckSum>\n')
            f.write(f'        <sqlFile path="{unix_path}" relativeToChangelogFile="false" />\n')
            
            # If there's a corresponding rollback script, add a rollback tag
            # Match both the script name and the folder path to ensure we get the correct rollback script
            script_dir = os.path.dirname(script_path)
            rollback_scripts = [r for r in scripts['rollback'] if r[1] == script_name and os.path.dirname(r[0]).replace('rollback', 'deploy') == script_dir]
            if rollback_scripts:
                rollback_path = rollback_scripts[0][0]
                rel_rollback_path = os.path.relpath(rollback_path, repo_name)
                # Convert Windows backslashes to Unix forward slashes for path compatibility
                unix_rollback_path = rel_rollback_path.replace('\\', '/')
                f.write(f'        <rollback>\n')
                f.write(f'            <sqlFile path="{unix_rollback_path}" relativeToChangelogFile="false" />\n')
                f.write(f'        </rollback>\n')
            
            f.write(f'    </changeSet>\n\n')
        
        # Close the changelog
        f.write('</databaseChangeLog>\n')
    
    logger.info(f"Generated {changelog_filename} at {changelog_path} for schema {schema_name}")
    return changelog_path, schema_name

def find_schemas(repo_name: str, medallion_layer: str, app_version: str) -> List[str]:
    """
    Find all schemas under the medallion layer that contain at least one SQL
    script following the required folder structure:
      src/sql/<medallion_layer>/<schema>/<major.minor>/<sql_type>/deploy/<script>.sql

    Schemas that exist as directories but have no conforming scripts are
    excluded so that empty changelog.xml files are never created.

    Args:
        repo_name: The name of the repository (root folder).
        medallion_layer: The data medallion layer (bronze, txn, silver, gold, or platinum).
        app_version: The application version used to filter by major.minor.
        
    Returns:
        A list of schema names that have at least one valid deploy script.
    """
    base_path = os.path.join(repo_name, 'src', 'sql', medallion_layer)
    
    if not os.path.exists(base_path):
        logger.warning(f"Path {base_path} does not exist.")
        return []

    major_minor_version = validate_version(app_version)

    # Get immediate subdirectories of the medallion layer (excluding 'release')
    candidate_schemas = [
        item for item in os.listdir(base_path)
        if os.path.isdir(os.path.join(base_path, item)) and item != 'release'
    ]

    valid_schemas = []
    for schema in candidate_schemas:
        scripts = find_sql_scripts(repo_name, medallion_layer, app_version, schema)
        if scripts['deploy']:
            valid_schemas.append(schema)
            logger.info(f"Schema '{schema}' has {len(scripts['deploy'])} valid deploy script(s) â€” included.")
        else:
            logger.warning(
                f"Schema '{schema}' has no deploy scripts matching the required structure "
                f"src/sql/{medallion_layer}/{schema}/{major_minor_version}/<sql_type>/deploy/<script>.sql â€” skipped."
            )

    return valid_schemas

def main():
    """
    Main function to parse arguments and generate the changelog.xml file.
    """
    try:
        args = parser.parse_args()
        
        # If app_version is not provided, read it from application.properties
        app_version = args.app_version
        if not app_version:
            app_version = read_app_version(args.repo_name)
            
                        # If app_version is still None (application.properties not found or doesn't have APP_VERSION)
            if app_version is None:
                logger.error("app_version is required when application.properties is not found or doesn't contain APP_VERSION")
                logger.error("Please provide --app_version parameter (format: major.minor.patch, e.g., '1.2.3')")
                sys.exit(1)

        # If schema is provided, generate changelog for that schema only
        if args.schema:
            changelog_path, schema_name = generate_changelog_xml(
                args.repo_name,
                args.medallion_layer,
                app_version,
                args.username,
                args.schema,
                args.workflow
            )
            if changelog_path:
                logger.info(f"Successfully generated {os.path.basename(changelog_path)} at {changelog_path} for schema {schema_name}")
            else:
                logger.warning(f"No changelog.xml generated for schema '{schema_name}' â€” no valid deploy scripts found.")
        else:
            # Otherwise, find all schemas and generate changelog for each one
            schemas = find_schemas(args.repo_name, args.medallion_layer, app_version)
            if not schemas:
                logger.warning(f"No schemas found under {args.medallion_layer} layer.")
                sys.exit(0)
            
            for schema in schemas:
                try:
                    changelog_path, schema_name = generate_changelog_xml(
                        args.repo_name,
                        args.medallion_layer,
                        app_version,
                        args.username,
                        schema,
                        args.workflow
                    )
                    if changelog_path:
                        logger.info(f"Successfully generated {os.path.basename(changelog_path)} at {changelog_path} for schema {schema_name}")
                    else:
                        logger.warning(f"No changelog.xml generated for schema '{schema_name}' â€” no valid deploy scripts found.")
                except Exception as e:
                    logger.error(f"Failed to generate changelog for schema {schema}: {e}")
        
    except Exception as e:
        logger.error(f"An error occurred: {e}")
        sys.exit(1)

def parse_args_and_run():
    """
    Parse command-line arguments and run the main function.
    This is the entry point when the script is run directly.
    """
    main()

if __name__ == "__main__":
    parse_args_and_run()
