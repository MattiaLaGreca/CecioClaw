"""Template parser for CecioClaw configuration validation.

Parses the YAML template file to extract:
- Required field markers (comments containing `(required)`)
- Default values for all fields  
- Dynamic key patterns (`<name>` placeholders)
- Field descriptions from inline comments

The template is the single source of truth — adding or modifying fields
requires ONLY editing the template file, no code changes needed.
"""

import re
from pathlib import Path


class TemplateParser:
    """Parses the config template and extracts validation metadata."""

    # Pattern to match dynamic key placeholders like <agent_name>
    DYNAMIC_KEY_PATTERN = re.compile(r'^<([^>]+)>$')
    # Pattern to match required marker in comments
    REQUIRED_MARKER = re.compile(r'\(required\)')
    # Pattern to match field descriptions: "field — description"  
    FIELD_DESC_RE = re.compile(r'(\w+)\s+—\s+(.+)', re.DOTALL)

    def __init__(self, template_path: Path):
        """Initialize with the path to the template file.

        Args:
            template_path: Absolute path to config_template.yaml
        """
        self._template_path = template_path
        # Parsed metadata (filled by parse())
        self.required_fields: list[str] = []
        self.default_values: dict[str, any] = {}
        self.field_descriptions: dict[str, str] = {}
        self.dynamic_key_patterns: list[tuple[str, str]] = []

    @property
    def template_path(self) -> Path:
        return self._template_path

    # ── Parsing ────────────────────────────────────────

    def parse(self):
        """Parse the template and extract all validation metadata."""
        from ruamel.yaml import YAML as RuYAML
        
        # Load raw text for comment extraction
        with open(self._template_path, 'r', encoding='utf-8') as f:
            self._raw_lines = f.readlines()

        # Parse structure (without comments for clean data)
        yaml_clean = RuYAML()
        yaml_clean.preserve_quotes = True
        yaml_clean.width = 120
        with open(self._template_path, 'r', encoding='utf-8') as f:
            self._parsed_yaml = yaml_clean.load(f)

        # Extract metadata from comments
        self._parse_required_fields_from_comments()
        # Extract defaults and dynamic keys from parsed structure  
        self._extract_defaults_and_dynamic_keys(self._parsed_yaml, '')

    @property
    def parsed_yaml(self):
        """Return the parsed YAML (loads on first access)."""
        if not hasattr(self, '_parsed_yaml'):
            self.parse()
        return getattr(self, '_parsed_yaml', None)

    # ── Comment extraction ──────────────────────────────

    def _parse_required_fields_from_comments(self):
        """Scan template comments for (required) markers and extract field paths."""
        in_section = ""  # track current section like "global" or "providers.<provider_name>"

        # First, identify top-level sections from the raw YAML structure + comments
        top_level_keys = []
        if self._parsed_yaml:
            top_level_keys = list(self._parsed_yaml.keys())

        extracted_fields = set()  # track fields we successfully extracted for validation

        for line in self._raw_lines:
            stripped = line.strip()

            # Detect section headers to track context
            if '─── Global' in stripped or '─── General' in stripped:
                in_section = "global"
            elif '─── Providers' in stripped or '─── Provider' in stripped:
                in_section = "providers.<provider_name>"
            elif '─── Agents' in stripped or '─── Agent' in stripped:
                in_section = "agents.<agent_name>"

            # Look for required markers in comments describing fields
            if self.REQUIRED_MARKER.search(stripped):
                # Extract field name from the comment line itself
                m = re.match(r'#\s+(\S+)\s+—', stripped)
                if m:
                    field_name = m.group(1)
                    full_path = f"{in_section}.{field_name}"
                    clean_path = full_path.lstrip('.')
                    if clean_path and clean_path not in self.required_fields:
                        self.required_fields.append(clean_path)
                        extracted_fields.add(clean_path)
                else:
                    # Could not extract field name from comment — emit warning
                    print(f"[WARNING] Template parser: (required) marker found but could not "
                          f"extract field name from line: {stripped}")

            # Also check inline descriptions like "type               — (required)"
            desc_match = re.match(r'#\s+(\S+)\s+—\s+(.+)', stripped)
            if desc_match:
                field_name = desc_match.group(1)
                description_text = desc_match.group(2).strip()

                # Check for required in the description itself
                if self.REQUIRED_MARKER.search(description_text):
                    full_path = f"{in_section}.{field_name}"
                    clean_path = full_path.lstrip('.')
                    if clean_path and clean_path not in self.required_fields:
                        self.required_fields.append(clean_path)
                        extracted_fields.add(clean_path)

        # Validate that required fields correspond to actual keys in the template structure
        if extracted_fields and self._parsed_yaml:
            for field_path in extracted_fields:
                if not _path_exists_in_dict(self._parsed_yaml, field_path):
                    print(f"[WARNING] Template parser: required field '{field_path}' does not "
                          f"match any key in the template structure — check your template comments")

    # ── Structure extraction ──────────────────────────────

    def _extract_defaults_and_dynamic_keys(self, data, prefix: str = ''):
        """Recursively extract defaults and dynamic key patterns from parsed YAML."""
        if not isinstance(data, dict):
            return

        for key, value in data.items():
            full_key = f"{prefix}.{key}" if prefix else str(key)
            clean_full_key = full_key.lstrip('.')

            # Check if this key is a dynamic placeholder (e.g., <provider_name>)
            if isinstance(key, str) and self.DYNAMIC_KEY_PATTERN.match(key):
                parent_prefix = prefix.rstrip('. ')
                if value and isinstance(value, dict):
                    # Track this as a dynamic key pattern  
                    self.dynamic_key_patterns.append((parent_prefix, key))
                    # Recurse into the structure under this dynamic key
                    self._extract_defaults_and_dynamic_keys(value, f"{prefix}.{key}")
            elif isinstance(value, dict):
                # Nested section — recurse deeper
                new_prefix = f"{prefix}.{key}" if prefix else str(key)
                self._extract_defaults_and_dynamic_keys(value, new_prefix)
            else:
                # Leaf node — check if it's a default or placeholder value
                val_str = str(value).strip('"').strip("'")
                if not self.DYNAMIC_KEY_PATTERN.match(val_str):
                    # This is an actual default value (not a <placeholder>)
                    clean_key = clean_full_key
                    if clean_key:
                        self.default_values[clean_key] = _yaml_value_to_python(value)

    def get_required_for_section(self, section_name: str) -> list[str]:
        """Get required fields for a specific top-level section.

        Args:
            section_name: Top-level key like "global" or "providers"

        Returns:
            List of dotted paths to required fields in that section
        """
        return [f for f in self.required_fields if f.startswith(f"{section_name}.")]


# ── Helpers ──────────────────────────────────────────────

def _yaml_value_to_python(value):
    """Convert a YAML scalar value to Python native type."""
    if value is None:
        return ""
    val = str(value)
    # Remove surrounding quotes
    if (val.startswith('"') and val.endswith('"')) or \
       (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    # Boolean conversion
    if val.lower() == 'true':
        return True
    if val.lower() == 'false':
        return False
    # Numeric conversion  
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        return val


def _path_exists_in_dict(data, path: str) -> bool:
    """Check if a dotted path exists in a nested dictionary structure.

    Handles dynamic key placeholders like `<provider_name>` by treating them as wildcards.

    Args:
        data: Nested dict to search.
        path: Dotted path string, e.g. "providers.<provider_name>.type".

    Returns:
        True if the path resolves to an existing key in the structure.
    """
    parts = path.split('.')
    current = data

    for part in parts:
        if not isinstance(current, dict):
            return False

        # Check for exact match first
        if part in current:
            current = current[part]
            continue

        # If no exact match, check if any dynamic placeholder matches this segment
        matched = False
        for key in current:
            if re.compile(r'^<([^>]+)>$').match(str(key)):
                # This is a dynamic placeholder — treat it as matching anything
                current = current[key]
                matched = True
                break

        if not matched:
            return False

    return True
