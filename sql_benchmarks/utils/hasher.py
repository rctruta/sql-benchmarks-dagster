import hashlib
import json
import os
import re
import ast
from .common import get_target_sql_dir
from .verify import compute_integrity_seal

def normalize_sql(content):
    """
    Standardizes SQL for hashing using Regex.
    Robust to Agent formatting, comments, and Jinja templates.
    """
    # 1. Remove Block Comments /* ... */
    content = re.sub(r'/\*[\s\S]*?\*/', ' ', content)
    
    # 2. Remove Line Comments -- ...
    content = re.sub(r'--.*', ' ', content)
    
    # 3. Collapse Whitespace (Handling newlines/tabs)
    content = " ".join(content.split())
    
    # 4. Remove Trailing Semicolon (
    content = content.strip().rstrip(';').strip()
    
    # 5. Canonicalize Case (Select -> select)
    return content.lower()

def normalize_python(content):
    """
    Parses Python code to AST and regenerates it.
    Ignores comments, docstrings, and formatting.
    """
    try:
        tree = ast.parse(content)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.Module)):
                continue
            if not (node.body and isinstance(node.body[0], ast.Expr)):
                continue
            val = node.body[0].value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                node.body.pop(0) # Remove Docstring
        return ast.unparse(tree)
    except SyntaxError:
        return content

def generate_experiment_hash(config_dict, root_dir):
    hasher = hashlib.sha256()

    # 1. Hash Config
    # Strip meta (not part of experiment identity) and canonicalize set-like
    # fields (so [medium, large] and [large, medium] produce the same ID —
    # see sql_benchmarks.canonicalization for the SET_LIKE_PATHS registry).
    # sort_keys=True canonicalizes dict-key order recursively; canonicalize()
    # handles the list-of-values dimension that json.dumps preserves in order.
    from ..canonicalization import canonicalize
    clean_config = {k: v for k, v in config_dict.items() if k != 'meta'}
    clean_config = canonicalize(clean_config)
    config_str = json.dumps(clean_config, sort_keys=True)
    hasher.update(config_str.encode('utf-8'))

    from . import common

    root_real = os.path.realpath(root_dir)
    sql_root = os.path.realpath(common.SQL_DIR)

    def hash_folder(folder_path, base_dir, extension, normalizer=None, exclude_dirs=()):
        base_real = os.path.realpath(base_dir)
        norm_folder = os.path.realpath(folder_path)
        if norm_folder == base_real:
            safe_folder = base_real
        else:
            if not norm_folder.startswith(base_real + os.sep):
                raise ValueError(f"Refusing to hash path outside project root: {folder_path!r}")
            safe_folder = norm_folder
        if not os.path.exists(safe_folder):
            return

        for root, dirs, files in os.walk(safe_folder):
            dirs[:] = sorted(d for d in dirs if d not in exclude_dirs)
            for file in sorted(files):
                if file.endswith(extension):
                    full_path = os.path.realpath(os.path.join(root, file))
                    if not full_path.startswith(base_real + os.sep):
                        continue
                    rel_path = os.path.relpath(full_path, root_dir)
                    hasher.update(rel_path.encode('utf-8'))

                    with open(full_path, 'r', encoding='utf-8') as f:
                        content = f.read()

                    if normalizer:
                        content = normalizer(content)

                    hasher.update(content.encode('utf-8'))

    # 2. Hash SQL Files
    target_sql_dir = os.path.realpath(get_target_sql_dir(config_dict))
    sql_base = root_real if target_sql_dir.startswith(root_real + os.sep) else sql_root
    hash_folder(target_sql_dir, sql_base, ".sql", normalizer=normalize_sql)

    # 3. Hash ALL Python that can change what a measurement means: the whole
    #    package — orchestration (assets/), engines (resources/), data
    #    generators (plugins/), and the root/utils machinery (config_loader
    #    assembles engine_params; system.py owns the cold-cache primitive).
    #    Excluded: api/ only READS results — it cannot affect a measurement —
    #    and experiments/ holds configs/results, which are hashed separately.
    #    The ID fingerprints the QUESTION; runtime conditions (engine
    #    versions, hardware) are recorded in the capsule metadata instead.
    hash_folder(
        os.path.join(root_dir, "sql_benchmarks"),
        root_real,
        ".py",
        normalizer=normalize_python,
        exclude_dirs=("api", "experiments", "__pycache__"),
    )

    return hasher.hexdigest()[:8]

def generate_integrity_seal(results_dir):
    """
    Generates a SHA-256 seal for the entire results capsule: every file in
    the capsule folder (CSV, fragments, metadata, config, README, dashboard),
    the seal file itself excluded. Detects silent modification of published
    results; it is a checksum, not a signature — code provenance is the
    Experiment ID's job, not this seal's.
    """
    return compute_integrity_seal(results_dir)