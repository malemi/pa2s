#!/usr/bin/env python3
"""Read installation ownership and retain verified provenance for safe maintenance."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager, redirect_stdout
from itertools import combinations
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import NamedTuple

CLIENTS = ('claude', 'codex', 'opencode', 'agy')
ROOTS = {'claude': '.claude', 'codex': '.agents', 'opencode': '.config/opencode', 'agy': '.gemini/config'}
# A feature's distinctive client entry point is evidence of that installed pair.
# Shared dependencies (for example doc-check.py shipped by supervision) are not.
MARKERS = {
    'claude': {'doc-harness': 'commands/doc-start.md', 'memory': 'commands/ai-new.md',
               'board': 'skills/board', 'dashboard': 'skills/dashboard', 'router': 'commands/router.md', 'reread': 'commands/sc.md',
               'scope-guard': 'commands/scope-guard.md', 'verification-warnings': 'commands/verification-warnings.md',
               'supervision': 'skills/supervisor', 'shortcuts': 'commands/nr.md'},
    'codex': {'doc-harness': 'skills/doc-start', 'memory': 'skills/ai-new', 'board': 'skills/board', 'dashboard': 'skills/dashboard',
              'reread': 'skills/sc', 'scope-guard': 'skills/scope-guard',
              'verification-warnings': 'skills/verification-warnings', 'supervision': 'skills/supervisor',
              'shortcuts': 'skills/nr'},
    'opencode': {'doc-harness': 'commands/doc-start.md', 'memory': 'commands/ai-new.md',
                 'board': 'skills/board', 'dashboard': 'skills/dashboard', 'reread': 'commands/sc.md', 'scope-guard': 'commands/scope-guard.md',
                 'verification-warnings': 'commands/verification-warnings.md', 'shortcuts': 'commands/nr.md',
                 'workers': 'agents/execute.md', 'orchestration': 'commands/orchestrator.md',
                 'migrate': 'commands/migrate-check.md'},
    'agy': {'doc-harness': 'skills/doc-start', 'memory': 'skills/ai-new', 'board': 'skills/board', 'dashboard': 'skills/dashboard'},
}
GLOBAL_MARKERS = {'dashboard': 'dashboard'}
RECEIPT = 'installation.json'


class Refusal(RuntimeError):
    pass


class UpdateRefusal(Refusal):
    pass


def exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def item_digest(root: Path) -> str:
    items = [root]
    if root.is_dir() and not root.is_symlink():
        for base, directories, files in os.walk(root, followlinks=False):
            directories[:] = [name for name in directories if name != '__pycache__']
            items.extend(Path(base) / name for name in directories + files)
    records = []
    for item in sorted(items):
        mode = item.lstat().st_mode
        payload = os.readlink(item) if item.is_symlink() else hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() else ''
        records.append([str(item.relative_to(root)), stat.S_IFMT(mode), stat.S_IMODE(mode), payload])
    return hashlib.sha256(json.dumps(records, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def manifest_rows(path: Path) -> list[list[str]]:
    if not exists(path):
        return []
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        raise Refusal('install manifest is not a regular owned file')
    data = path.read_text(encoding='utf-8')
    if data and not data.endswith('\n'):
        raise Refusal('install manifest has an incomplete last row')
    rows = []
    for number, line in enumerate(data.splitlines(), 1):
        fields = line.split('\t')
        if (len(fields) not in (4, 5, 6) or fields[1] not in ('copy', 'symlink', 'retired')
                or not Path(fields[2]).is_absolute()
                or any(value and not Path(value).is_absolute() for value in fields[3:5])):
            raise Refusal(f'invalid install manifest row {number}')
        rows.append(fields + [''] * (6 - len(fields)))
    return rows


def read_manifest(path: Path) -> dict[Path, list[str]]:
    return {Path(row[2]): row for row in manifest_rows(path)}


def unchanged(path: Path, entry: list[str]) -> bool:
    if not exists(path) or path.lstat().st_uid != os.getuid():
        return False
    if entry[1] == 'symlink':
        return path.is_symlink() and os.readlink(path) == entry[3]
    if entry[1] == 'copy':
        return not path.is_symlink() and bool(entry[5]) and item_digest(path) == entry[5]
    return False



def effective_entries(rows: list[list[str]]) -> dict[Path, list[str]]:
    """Last records, with descendants superseded by verified directory copies."""
    positions = {}
    predecessors = {}
    for index, row in enumerate(rows):
        destination = Path(row[2])
        if row[1] == 'retired':
            predecessors[destination] = positions.get(destination, -1)
        positions[destination] = index
    directories = {}
    result = {}
    for path, index in positions.items():
        row = rows[index]
        if row[1] == 'retired':
            result[path] = row
            continue
        for parent in path.parents:
            latest = positions.get(parent, -1)
            if latest <= index:
                continue
            retired = rows[latest][1] == 'retired'
            later = predecessors[parent] if retired else latest
            if later <= index or rows[later][1] != 'copy':
                continue
            if parent not in directories:
                candidate = parent
                if retired:
                    if exists(parent) or not rows[latest][4]:
                        continue
                    candidate = Path(rows[latest][4])
                directories[parent] = candidate.is_dir() and unchanged(candidate, rows[later])
            if directories[parent]:
                break
        else:
            result[path] = row
    return result


# v9.26 introduced the closing selected-assets row, before retained refresh.
# These item digests bind the tagged files and directories (including their
# content, type, paths and permission bits) to one reviewed layout. Variants
# come from actual Git archive extraction and cp -r under umask 000/002/007/
# 022/027/077, unmasked Git archive modes, and the recorded tarfile data-filter
# directory/file mode combinations. Release provenance is separate.
class LegacyLayout(NamedTuple):
    app: frozenset[str]
    closing: frozenset[str]
    board_helpers: bool
    doc_check: frozenset[str]
    board_app: frozenset[str]
    memory: frozenset[str]


LEGACY_LAYOUTS = {digest: layout for layout in (
    # v9.26.0
    LegacyLayout(
        app=frozenset((
            '45c0a5b20974b13242c2d9e7efff6c52acfae55e503614ad2041cb625834bbdf',
            '89df37aec58bff3581fbfde12e9abc532700260405f769c5a08de206aca9ee28',
            '66aa7a7ed2537371055f31ca81ff4d08163824fc3eddbc20f682b9fa1281cbd4',
            '54c160668e48eef4afddf3a2990f1f22bc1c183da6fd8c3485c73f11a3783137',
            '257a9d5561d25b21443fed6c1c55cb9dbcd57853cc0b2ad8b336f2541134d6bb',
            '8e28a21549df328398e1b91ef1f5f8a1f4e2b9e1bec2fc6487f4b2e445d0196d',
            '3a0fe2cb2abb78fa376df9fda93e29ee6753b5f9fc67b814491f25fee4e8fdf9',
            'ec2bf2918c53f533fe70af674b37408d885cb457404c555bda499e0d085f0411',
        )),
        closing=frozenset((
            '45745b47e398d706679d9472605737db4f15481f60d44287c1f705d9291d41b6',
            '79e8a786633509ea8078bcf86e5c1f09692bc2a429404036b96bebc1342ebae8',
            '2896f9a480b47a9bb3e6fe00e4ff373e6df8a830a5852295d884e6a9459c4144',
            '64d1db499676bbd810a9c0a801ac9dc4703c6153455bf60440d6b9e37809fa97',
            'e009744b7d6e6381dc4219d226f96eb69201c60a0baab3c4a3f4b7a621d4f425',
            'b756254641f1c6ae98fe088f9c298ea619a8f8e93ed40cbfaa773e02c1b196d7',
        )),
        board_helpers=False,
        doc_check=frozenset((
            'ba50ec3d37cc7988ad0c49eb64429b7e7050ce6b8590c4c6a4a5aafea027c686',
            '6b18c9ccfeb4a330a2af904cb455fff3f40f7982be6374b3d7dacfd886a922db',
            '63e43875105a841e6836b101e8f2d1fd2807e517caa4cc84200de18a5555d794',
            'b86becd183d0f4b0b98888f178a526153c41dc3cc5476b3ec584c5532435e056',
            '2564d1007a215e9b6806e48378c1f2e31e686d99710fee8db6fc3370f4a09676',
            '627eaa5ba7b173fba95764d70b517417a06ec6c5befb43a07d5de6e7881697d8',
        )),
        board_app=frozenset((
            'c49aa13f6efaee1e0f8403252eb5f34a6cec878e23b3b48e570027ba47763395',
            '98a386157774b051c4cfdc99b6e4bb74d4771ae3b72cd3e91b2f18a668ff3c5e',
            'df9c933b7200170b18154604cc9c56e24a2ac1a6c1b784c7c0fd8a33b7afb714',
            'efb2ddc49e50cd950aec59f162bd21c38deb11cb72fd5bf2657eb5ff8dc04506',
            '5be01ea31cab66069e4f282f44d4921ecab62b1017a67528d94199c903cf6cbb',
            '9f677796a3fc2ba328a64185ce9f04ba43239a8c71c0b81c4d74282130c35216',
            '9b16d0abc473577957e71b1f6b5cf5fbafec0744c54bafbff53de79d40219c35',
            'd53315315b1f619e60b021990ec54b471ab6c492df9bf08f89c125ccc5e82192',
        )),
        memory=frozenset((
            '643c7edfa09699f9310dae206e41f77cb0edb031d6914f6293f527dc619d332f',
            '87aa19ec835362305a97160d16e8bc37ef6f294c9e55d154c8fee3600f7d76a0',
            'c65ebd1519464061f801ca5aa9a307340905fc0b5ff208e3517b329c287d0cca',
            '81cee0b22f86c29c5873e3d05a2de44fb1d67376fc46f4d051c7c6994330d448',
            '86ba22e5ec9abda1af8476f4d88037792dd2290307c8bbfce7d61ac37bc13299',
            '9ed3a6c1dc1befb5f3532db11429b597776aaf3c7a457b9fe306680c3ab8da00',
            'e30b8fa33ac49093996b0b420656fc5144911a8cd9d6220ee7019fb65b4f9e3b',
            'c52266c852265d6ebe61ad4c76f732ad2ca195be5313d9b2d25de97c013a8c4f',
        )),
    ),
    # v9.27.0
    LegacyLayout(
        app=frozenset((
            '7e5f79a1b71c85d87433580b6353f185f22162eef4646f1ad8e0ad3f0322146f',
            'e9226173a1bbdafa39ca53995dbefa3cf9cce43e833f5dea7aafce63fbb38651',
            '5e8704b2616d38028313c80c930ab06c9c93821d3376b6e1c85383b92934975d',
            'd784db4aa56490c853046d14c30b0731b69b9eb45effb959fbe31ff219bc8ed4',
            'b7098a457579c9fb4782ab0c15aa3cc5101ef030645bfa0602a6cfec0edaec77',
            '0016600e82293d8a1dfbe217b821a552de0f7e87f80b843fe2d72cc837634058',
            'c79ae6f046f718b409eeb1903fea83ebe42bdd6852b2e09dd1b079f73f92fcad',
            '4b75f8389ae88c6bfcfd46e73618a1c4447f0e427862b5c3f308199f7573c2aa',
        )),
        closing=frozenset((
            '45745b47e398d706679d9472605737db4f15481f60d44287c1f705d9291d41b6',
            '79e8a786633509ea8078bcf86e5c1f09692bc2a429404036b96bebc1342ebae8',
            '2896f9a480b47a9bb3e6fe00e4ff373e6df8a830a5852295d884e6a9459c4144',
            '64d1db499676bbd810a9c0a801ac9dc4703c6153455bf60440d6b9e37809fa97',
            'e009744b7d6e6381dc4219d226f96eb69201c60a0baab3c4a3f4b7a621d4f425',
            'b756254641f1c6ae98fe088f9c298ea619a8f8e93ed40cbfaa773e02c1b196d7',
        )),
        board_helpers=True,
        doc_check=frozenset((
            'ba50ec3d37cc7988ad0c49eb64429b7e7050ce6b8590c4c6a4a5aafea027c686',
            '6b18c9ccfeb4a330a2af904cb455fff3f40f7982be6374b3d7dacfd886a922db',
            '63e43875105a841e6836b101e8f2d1fd2807e517caa4cc84200de18a5555d794',
            'b86becd183d0f4b0b98888f178a526153c41dc3cc5476b3ec584c5532435e056',
            '2564d1007a215e9b6806e48378c1f2e31e686d99710fee8db6fc3370f4a09676',
            '627eaa5ba7b173fba95764d70b517417a06ec6c5befb43a07d5de6e7881697d8',
        )),
        board_app=frozenset((
            'c1d70bb67b5f109a4dfb11be47086e8ee38cd05543685e64360ba748012921db',
            '9c23f63286a6962f73631ff297653e777a04461212abdd8fcb15a6e9fd7e441e',
            '4c0a29308dba5b3256a9c70526cb75fb21f87371a2c080cd66a1cfa66d2c9c1b',
            '4aa8f92af9acfd0bc53d3e7dff79816ac1a211ff7c1ab581c2d612216bae39bc',
            '71cf2a1c27d0e3fccd15fa18e5094b8146aa7e986900a0fb3987c3cf13f86b05',
            '097840162bcc5f2eaf2756aeb8360125bbc1fc1185859acddc0770b4f7dc0e53',
            '0856e2f03878c555a322abcdfffe111a812d1e54ef930a1a90a7ee314e455be2',
            '858308a5ca7647896a1b20bab8dfd345cee7af583328ca51f855a851a1021eaf',
        )),
        memory=frozenset((
            '7da7cb88869c8a89f9889274a6acb5f4a100ec8b0b9119f80ae58b928c7be045',
            '3c10258a8fbed1a9e349d8d9ad860b9726cc93f3d117348a7dbc3c322e7e4984',
            '0c07af13116d0d70eab2b07ac08455953d079969ce73656c40c746c64ff6dc68',
            '87c019e126cf0b1438d9ebb7115ce856a1780396fc44c78c227bde3d05314c32',
            'a632f283e7daad464d6e1f6b0668604222807bf62918c1515af90a88a37e1828',
            '973b61e08d03dcdc06eb2d58064d12df2787d7c34d414f51fb431e443c1fe127',
            'afd4c2450c7fa49f6a2b0f479c5d20b9596c6f1f94d256f0a84035d11a715864',
            '9023ebff65dbd9e0f57584678829291c78b1764564e137a72f1d75db1f7c579d',
        )),
    ),
    # v9.27.1
    LegacyLayout(
        app=frozenset((
            '84e456fc072bcc5dbe0cf0da0d4c9921d6abae15c440d8eb236c46345e9f83bd',
            'edf7a7c956ee52d2fe881755e68e50eb636758cc81a9734c28fdb4cd11238232',
            'f2dd55ff50a1e6ad733d35040952db2f7105396195095316f03603e04a85b7fc',
            '52877a89d5c0fe0f95701eb8f4b60436ccabdf0843fd433f870d3790c7904359',
            'dc0cd7e521f1ed7d65eb2ee4aa1d5545397d59916c84991acfcb6a1b713904e6',
            '39d7878382b1ad9a9f3d02b1647db72b6702da960db440b2a6e8b0956e346ee1',
            '67384f2517649116afd9b873465816bc71627be4859c0888fda6ffa3ec78f280',
            'eb79846efac7f8f0886209455ee762db65f931f67775d8f6905b469f0d8e7a28',
        )),
        closing=frozenset((
            '5747d26a12a9d829cafe4d413945cc1189c188bf3050dd9b153524574f615392',
            '90076cbc1b7c20e15ba99dbac5b2283109dc049b8a0905c06e723add9e8826a1',
            'bb377c390ed5b38e73f149ab09f01f8cc8b004e5df58c145c98f2f3af5fbaaf0',
            '72918775522b53c897e31f0d2fafd00c89f61704dd03c5e029492d9b5df05e05',
            '4687411f686bbcacaadce358acf577b7f6294b8e09eac678340791284f7f4d20',
            '9883255542033fbef41b5f13736ad1df6dfb79d00b66eedcb08965b079654892',
        )),
        board_helpers=True,
        doc_check=frozenset((
            'ba50ec3d37cc7988ad0c49eb64429b7e7050ce6b8590c4c6a4a5aafea027c686',
            '6b18c9ccfeb4a330a2af904cb455fff3f40f7982be6374b3d7dacfd886a922db',
            '63e43875105a841e6836b101e8f2d1fd2807e517caa4cc84200de18a5555d794',
            'b86becd183d0f4b0b98888f178a526153c41dc3cc5476b3ec584c5532435e056',
            '2564d1007a215e9b6806e48378c1f2e31e686d99710fee8db6fc3370f4a09676',
            '627eaa5ba7b173fba95764d70b517417a06ec6c5befb43a07d5de6e7881697d8',
        )),
        board_app=frozenset((
            '9e31deec51c30b1fa6f9cc0ce085bc8a3046fae136d77cb3ee62fba2d6a5ef84',
            'ae07e03563dd509dfddb9de95c4728d99c351329e9f37abc0f1d6e0b9b0762f4',
            'bfc018e2c43414e30af990df7fee54fffcae3906ec27efdc91baa9f49acb4bc8',
            'fea053148476483767919905221214f1f92cdd3cadb2afc4a45958cd8b92b653',
            '52100edd9b6e540eea6137dcbf90a0405d5d09e0a03415834f5b2000de568c20',
            'ecaf88c94ef0b815770ac64f3f86029d4740b211baa1779245ec7de06ccf9c44',
            '0c24c3b786b0ad4d1959bb28a9e1460198cd66a7a2945a3f687afde773426183',
            '56633fa7926ea366085938ff69f7cf81221b49834e23b46d49eadd2fd0e4b351',
        )),
        memory=frozenset((
            '7da7cb88869c8a89f9889274a6acb5f4a100ec8b0b9119f80ae58b928c7be045',
            '3c10258a8fbed1a9e349d8d9ad860b9726cc93f3d117348a7dbc3c322e7e4984',
            '0c07af13116d0d70eab2b07ac08455953d079969ce73656c40c746c64ff6dc68',
            '87c019e126cf0b1438d9ebb7115ce856a1780396fc44c78c227bde3d05314c32',
            'a632f283e7daad464d6e1f6b0668604222807bf62918c1515af90a88a37e1828',
            '973b61e08d03dcdc06eb2d58064d12df2787d7c34d414f51fb431e443c1fe127',
            'afd4c2450c7fa49f6a2b0f479c5d20b9596c6f1f94d256f0a84035d11a715864',
            '9023ebff65dbd9e0f57584678829291c78b1764564e137a72f1d75db1f7c579d',
        )),
    ),
    # v9.28.0
    LegacyLayout(
        app=frozenset((
            'c3e011b5551b499d6fdb5c078a962f8a08253a8869a9af14b216fce3476e2ee5',
            '5428924cdd7030a4caa7e4d8ccba2338a2a7a74a2dff34019749770ed6f2456f',
            '908b10f2c6c38fb79e7e7ffb1042e81b1f6d97806b82de860e4fea34ee0a0a64',
            'd97f23a3db1ec7f6fb4fd09e3f88f0a9be6ee6dcb488588bdbfc07e017c9bf97',
            'e32ab0652474f7bb37fd5a12a62d51aa7cca19ed7d333b652cb7a7d4324609f6',
            '1f47a199f53fe254d2c333b53f3422ddf7600ce1a86c22f69421f81c2346d493',
            '6179999493276c9604b00e50152152f16d5f348cd5d6b7f1ebaf16ae6b3ab5a3',
            '5e43c590d532d36215312890daa7db75b39f733a3f581c6d4beba30f6114e9ea',
        )),
        closing=frozenset((
            'c8d865803aec91d7e263b813d2f77e9bfe60f3d610477297d14a82c723f7e4e9',
            '5a42478fd7df31306087eadc3fcb1ba488cc4712a39d5f56e1a6a74372f6f41a',
            'cbcbeaaf2d852e6da4f58ed9b0364285cd0560b9d82eb62d5c6fd97061f6f3e6',
            '652e92d1cbea55211acb15c8de3d4e19dd24ce1bd1af88c2cad8f036c567f1fb',
            '6a4439962f4374933475c2a09e8b0a4103c62aa5e69848ecb37813b68320bce1',
            '69199b60a9acbcecde18f834f153bbf1250f03b4bd99ffb60530376decb1771a',
        )),
        board_helpers=True,
        doc_check=frozenset((
            '7c867483322937e1ba4a3cb0ff63b3fd3cdc5a8982690196949b1c5c41ac72f3',
            '0126740db4f456575814b6775e689a65d39af88dcb5c81e39ea5ae7c2de5b4c0',
            'a0efcf72d63efacdc69118aab2c79a2ec38265d4587a336337513f4048964a99',
            'ebd541f534b8a5284d51e6c1695438ce3ea1412d2745121fdd06354a7629c4ed',
            'fbdccbd90514ff62889eb7b1860895e7b27ac40248fc7da80aec1aa15f54bc25',
            '474d7a50adde0f9b17f463023b3e9b751e0bf092209f5c53651da30e76d8af2f',
        )),
        board_app=frozenset((
            'ac2f7a0a53deef1868559ab6f779c10ade79e8981f82ee655aa14b6029ecde00',
            '4bb3106b4ee955dd073f4fec7030aea880c50982015701a8a2f87d1520eea9b8',
            '0af2a8c7567f8b8d1eb5317305e2d0f8ddb0ef85bbbe25f7e81ba16abe31ca02',
            'cd6cdec59fecc1410c60f66fcc8d95b698aaff40ec5dfcccde2ba4237190639c',
            '9a6c8f640a152f65ddee2eaa6dc405ee79a3d82a7dab54d7dd833facf107d66b',
            '0656fe561a0019f4e047f2672a80b08f3d87803c95975f5c19b0165bcacd9a16',
            '371ba2ec8837449f193080c10d35fb47f6ddab2928ababd2577a9a5dae7cf1be',
            '2ba7d3255db55335348780113c7925bc352f585e04c0a5fb67c3a82d80f350a4',
        )),
        memory=frozenset((
            '1e17d405f65c74cb0ec910f4df98f58b71669a5ec2286553e9b2b28d806c12a1',
            'fec1484f10f000afc12ab9a3a8dd7f020e140f596b76189e172cabb45f0b1334',
            'd5f9d5cf327a4a00d554a17232899aa0888824396e09d87eb5fad58c11195be1',
            '9b1fdfa95b5b83e8dfd8c91a517448b9e92e777ff3603795f40fb5657fb7a11b',
            '3b668907158dc5a4f79cb7727127df0c3a70829260216b5eb9fca4061baf18b0',
            '0c27fee1863f93401ce2ede68a73b566cbed95576615156d57f641075bdf856a',
            '169a01dca1722aee7cf66cb2f2b6e21a829dd1ebb22aa2ea7be4868dd3faa0b8',
            'a9bd12b2d6cd8deab3d8d8ff1a225209dbe8fb3912a2b66126d72c5a2a3313c1',
        )),
    ),
) for digest in layout.app}
LEGACY_ENTRY = frozenset((
    '44f93ed450687748ce46ab8fa71f51fb13179de14af2ad5a63333bd7625f1e0f',
    '7e4576a62ede813723520d96c802e96f9386f1319542d67a52cae49099746c76',
    'edc5fc0130d0b74f3071cbe3511ed5b8d7727389f37a2dc623bb84aad68b8270',
    '7fcffecb3c71f86241f37e836055626e3ab1417031b5f515c1d4ecba3fb56a4f',
    'ee9a36de237c51bd6cca647ba3a7d74154f854905a289dc25172d44453583a14',
    '4d190a89c5cd6bc11657afaac14d6f2d165ba884312b664e19ffb99a1084d926',
))
V929_APP = frozenset((
    '1678cefa1205b08efcb8a86e522c5033b8df9c22d81df9cd79339f51ae1ceb5a',
    '6543b5d2d81f6c5ac762db22a5e11d50aa4de6b4439bcaac4e0a2fbe2bcd6209',
    'c1a35df2fd9b76273c789533400b33a41ec8afd7ba41069448f9724be6488d3e',
    '3a04e5c1f3dcd87b76e6996a81a09d52089cd69b8fb934240c47d218855709b4',
    '7737eb60277887d2116788f4eccb395c4660f4cc550ed9553d4ec130b63f53e9',
    '9d875408d072bf976d702d03f5c9fe9873dab6f6f1bbcfd54b2e8314addef198',
    'ae65f370e07a0adffb812ed31b59f5c10ab1fdf89e0c394b0847d64477cacd77',
    'ff64fcb079aeb4b584e9d6219101ee4da8eb571e5792fd1ab1f8217c87983910',
))
# The earlier receipt-bearing P0 installer (64b636b) used the v9.28 app
# and closing script, but introduced these exact launcher and inventory files.
# Correlate the three closing fingerprints from actual archive/copy modes.
P0_RECEIPT_CLOSINGS = frozenset((
    (
        '5a42478fd7df31306087eadc3fcb1ba488cc4712a39d5f56e1a6a74372f6f41a',
        'baf44382489594d0b64596f75d8220b174dff0a54272ac2e9e0813e2c240dd2d',
        '698b8572e0c186dd80e00e757ec2370ffa4bbe42274a73cf1ae409aab829e805',
    ),
    (
        '652e92d1cbea55211acb15c8de3d4e19dd24ce1bd1af88c2cad8f036c567f1fb',
        'e83b3a34dfeeec716ebc88f879074f77c2706b5bc7985a284a9c437d167738c9',
        'f84636289d7a33b6d58f1eaa9330001da3eb26030b9a7854d6c6a944d372fc99',
    ),
    (
        '6a4439962f4374933475c2a09e8b0a4103c62aa5e69848ecb37813b68320bce1',
        'fb96f64344bb8ed51ea808775748fb05871dbcda7c07dc685de409f303673c2a',
        '60df3e11e30176085ef3fe3c5e0a475aeb383bc5ec1bd5ff5a2ca7de0a901c46',
    ),
    (
        'c8d865803aec91d7e263b813d2f77e9bfe60f3d610477297d14a82c723f7e4e9',
        'd418bd61cde6ba2a327d2651169bde0b6d867115b8bae6ea19fe611017874c7c',
        '18a090dbc2b9de9f15a6d3ac34702a96ed85deaf5a3ce82db9d8f00dabdfbae1',
    ),
    (
        'cbcbeaaf2d852e6da4f58ed9b0364285cd0560b9d82eb62d5c6fd97061f6f3e6',
        'e27ffa3d2a13344b265e60b4db2105628e194783062999245c611971fc35c56f',
        '7f8ed7dbd42348e2e995c4f25ca73208b9646b8fc8f333c73cb72015378e47d5',
    ),
))
LEGACY_ORDER = ('claude', 'codex', 'agy', 'opencode')
LEVELS = ('low', 'medium', 'high')
DOC_SHARED = (
    *(('shared/scripts/' + name, name) for name in ('doc-check.py', 'doc-evidence.py', 'doc-keywords.py',
       'doc-compat.py', 'doc-migrate.py', 'skill-path.py')),
    ('shared/templates/AGENTS.block.md', 'AGENTS.block.md'), ('shared/templates/legacy', 'legacy'),
    ('shared/doc-end/release.md', 'doc-end/release.md'), ('shared/doc-end/oversized.md', 'doc-end/oversized.md'),
    ('shared/scripts/ai-help.sh', 'ai-help.sh'), ('shared/scripts/ai-tutorial.sh', 'ai-tutorial.sh'),
    ('shared/tutorial.md', 'tutorial.md'), ('shared/scripts/ai-budget.py', 'ai-budget.py'),
    ('shared/scripts/resolve-models.py', 'resolve-models.py'), ('shared/roles/requirements.json', 'requirements.json'),
    ('shared/roles/agents.json', 'agents.json'), ('shared/roles/models.json', 'shipped-models.json'),
    ('shared/scripts/budget_cron.py', 'budget_cron.py'), ('shared/supervision/cron_lock.py', 'cron_lock.py'),
)
DOC_TAIL = (('shared/scripts/auto_av.py', 'auto-av/auto_av.py'),
            ('shared/scripts/completion_check.py', 'auto-av/retired_completion.py'),
            ('shared/shortcuts/av.md', 'auto-av/av.md'), ('shared/shortcuts/selector.md', 'auto-av/selector.md'))


def marker(home: Path, client: str, feature: str) -> Path:
    return home / ROOTS[client] / MARKERS[client][feature]


def marker_source(client: str, feature: str) -> str:
    if feature in ('board', 'dashboard'):
        return 'shared/skills/' + feature
    if feature == 'doc-harness' and client in ('claude', 'opencode'):
        return 'shared/commands/doc-start.md'
    return client + '/' + MARKERS[client][feature]


def doc_assets(kit: Path, client: str) -> list[tuple[str, Path]]:
    if client in ('codex', 'agy'):
        return [('codex/scripts/agent-roster.py', kit / (client + '-agent-roster.py')),
                (client + '/AGENTS.block.md', kit / (client + '-AGENTS.block.md'))]
    roles = ('debugger', 'execute', 'reviewer', 'verify') if client == 'claude' else ('verify', 'debugger')
    return [(f'{client}/agents/{level}/{role}.md', kit / f'agents/{client}/{level}/{role}.md')
            for role in roles for level in LEVELS]


def client_roles(home, kit, client, roles, budget):
    sequence = []
    for role in roles:
        sequence.append((f'{client}/agents/{budget}/{role}.md', home / ROOTS[client] / f'agents/{role}.md'))
        sequence.extend((f'{client}/agents/{level}/{role}.md', kit / f'agents/{client}/{level}/{role}.md')
                        for level in LEVELS)
    return sequence


def legacy_doc_block(home, kit, clients, budget, workers):
    sequence = [(src, kit / dest) for src, dest in DOC_SHARED]
    for client in LEGACY_ORDER:
        if client not in clients:
            continue
        client_root = home / ROOTS[client]
        if client in ('claude', 'opencode'):
            sequence.extend((f'shared/commands/{name}.md', client_root / f'commands/{name}.md')
                            for name in ('ai-budget', 'ai-help', 'ai-tutorial', 'doc-create', 'doc-end', 'doc-start'))
            sequence.extend((f'shared/skills/{name}', client_root / f'skills/{name}')
                            for name in ('ai-update-features', 'doc-critic', 'kit-role-rules', 'pa2s-tutorial', 'test-prune'))
            if client == 'claude':
                sequence.extend(client_roles(home, kit, client, ('debugger', 'execute', 'reviewer', 'verify'), budget))
        else:
            sequence.extend((f'{client}/skills/{name}', client_root / f'skills/{name}')
                            for name in ('doc-create', 'doc-start', 'doc-end'))
            sequence.extend((f'shared/skills/{name}', client_root / f'skills/{name}')
                            for name in ('doc-critic', 'test-prune', 'ai-update-features', 'pa2s-tutorial'))
            roles = ('debugger', 'execute', 'plan', 'reviewer', 'verify')
            extension = 'toml' if client == 'codex' else 'md'
            agent_dir = home / '.codex/agents' if client == 'codex' else client_root / 'agents'
            sequence.extend((f'{client}/agents/{name}.{extension}', agent_dir / f'{name}.{extension}') for name in roles)
            sequence.extend(doc_assets(kit, client))
    sequence.extend((src, kit / dest) for src, dest in DOC_TAIL)
    if 'opencode' in clients and not workers:
        sequence.extend(client_roles(home, kit, 'opencode', ('verify', 'debugger'), budget))
    return sequence


def legacy_memory_block(home, kit, clients):
    sequence = [('shared/scripts/session_recall.py', kit / 'recall'),
                ('shared/session_scan.py', kit / 'session_scan.py'), ('shared/memory', kit / 'memory')]
    for client in LEGACY_ORDER:
        if client not in clients:
            continue
        client_root = home / ROOTS[client]
        if client != 'opencode':
            sequence.append((client + '/skills/recall', client_root / 'skills/recall'))
            names = ('ai-new', 'ai-resume')
        else:
            names = ('recall', 'ai-new', 'ai-resume')
        for name in names:
            rel = f'commands/{name}.md' if client in ('claude', 'opencode') else f'skills/{name}'
            sequence.append((client + '/' + rel, client_root / rel))
        if client == 'opencode':
            sequence.extend([('opencode/plugins/memory.ts', kit / 'memory-opencode/memory.ts'),
                             ('opencode/plugins/memory-delivery.js', kit / 'memory-opencode/memory-delivery.js')])
    return sequence


def legacy_board_block(home, kit, clients, layout, supervision, memory):
    sequence = [('shared/scripts/board.py', kit / 'board'), ('shared/board', kit / 'board_app')]
    if layout.board_helpers and not supervision:
        sequence.extend([('shared/supervision/ledger.py', kit / 'supervision/ledger.py'),
                         ('claude/supervision/transport.py', kit / 'supervision/claude_transport.py'),
                         ('codex/supervision/transport.py', kit / 'supervision/codex_transport.py')])
        if not memory:
            sequence.append(('shared/session_scan.py', kit / 'session_scan.py'))
    sequence.extend(('shared/skills/board', marker(home, client, 'board'))
                    for client in LEGACY_ORDER if client in clients)
    return sequence


def legacy_doc_intermediate(home, kit, clients, layout, memory, warnings, supervision):
    """Optional v9.26–28 blocks between selected doc-harness and dashboard."""
    router = []
    if 'claude' in clients:
        router = [('claude/scripts/router-hook.py', kit / 'router-hook.py'),
                  ('claude/commands/router.md', marker(home, 'claude', 'router'))]
    reread = [('shared/roles/reread-checklist.md', kit / 'reread-checklist.md')]
    if clients & {'codex', 'opencode'}:
        reread.append(('shared/shortcuts/sc-core.md', kit / 'sc-core.md'))
    if 'claude' in clients:
        reread.append(('claude/scripts/reread-hook.py', kit / 'reread-hook.py'))
        reread.append(('claude/commands/sc.md', marker(home, 'claude', 'reread')))
    if 'opencode' in clients:
        reread.append(('opencode/commands/sc.md', marker(home, 'opencode', 'reread')))
    if 'codex' in clients:
        reread.append(('codex/skills/sc', marker(home, 'codex', 'reread')))
    registration = ('shared/scripts/verification_warnings_register.py', kit / 'verification-warnings/register.py')
    warning_block = [('shared/scripts/verification_warnings.py', kit / 'verification-warnings/verification_warnings.py'), registration]
    if 'claude' in clients:
        warning_block.extend([('claude/scripts/verification-warnings-hook.py', kit / 'verification-warnings/claude/verification-warnings.py'),
                              ('claude/commands/verification-warnings.md', marker(home, 'claude', 'verification-warnings')),
                              ('claude/scripts/lead-reminder-hook.py', kit / 'verification-warnings/claude/lead-reminder.py'),
                              ('claude/commands/lead-reminder.md', home / ROOTS['claude'] / 'commands/lead-reminder.md')])
    if 'codex' in clients:
        warning_block.extend([('codex/scripts/verification-warnings-hook.py', kit / 'verification-warnings/codex/verification-warnings.py'),
                              ('codex/skills/verification-warnings', marker(home, 'codex', 'verification-warnings'))])
    if 'opencode' in clients:
        warning_block.extend([('opencode/plugins/verification-warnings.ts', kit / 'verification-warnings/opencode/verification-warnings.ts'),
                              ('opencode/commands/verification-warnings.md', marker(home, 'opencode', 'verification-warnings'))])
    if not clients & {'claude', 'codex', 'opencode'}:
        reread = warning_block = []
    repair = [registration] if clients & {'claude', 'codex'} else []
    supervisor = []
    if clients & {'claude', 'codex'}:
        assets = ('__init__.py', '__main__.py', 'cli.py', 'store.py', 'scheduler.py', 'cron.py', 'cron_lock.py',
                  'harness.py', 'control.py', 'runtime.py', 'ledger.py', 'observe.py', 'authority.py', 'review.py',
                  'requirements.txt', 'POLICY.md', 'COMMANDS.md', 'goal_acceptance.py', 'goal_child.py', 'goal_client.py',
                  'goal_driver.py', 'goal_native.py', 'goal_service.py', 'goal_setup.py', 'goal_store.py', 'goal.service')
        supervisor = [(f'shared/supervision/{asset}', kit / 'supervision' / asset) for asset in assets]
        supervisor.extend([('codex/supervision/transport.py', kit / 'supervision/codex_transport.py'),
                           ('claude/supervision/transport.py', kit / 'supervision/claude_transport.py')])
        if not memory:
            supervisor.append(('shared/session_scan.py', kit / 'session_scan.py'))
        for client in ('codex', 'claude'):
            if client in clients:
                supervisor.append((client + '/skills/supervisor', marker(home, client, 'supervision')))
        if not warnings:
            supervisor.append(('shared/scripts/verification_warnings.py', kit / 'verification-warnings/verification_warnings.py'))
    return [(router, None), (reread, None), (warning_block if warnings else repair, None),
            (supervisor if supervision else [], None),
            (legacy_memory_block(home, kit, clients) if memory else [], (2, layout.memory)),
            (legacy_board_block(home, kit, clients, layout, supervision, memory), (1, layout.board_app))]


def legacy_suffix(home, kit, clients, budget):
    """The ordered optional feature blocks after the legacy dashboard pair."""
    scope = [('shared/scripts/scope_guard.py', kit / 'scope-guard/scope_guard.py'),
             ('shared/scripts/scope_guard_register.py', kit / 'scope-guard/scope_guard_register.py')]
    for client in ('claude', 'codex', 'opencode'):
        if client in clients:
            source = (f'{client}/scripts/scope-guard-hook.py' if client != 'opencode' else 'opencode/plugins/scope-guard.ts')
            scope.append((source, kit / f'scope-guard/{client}/scope-guard.{"ts" if client == "opencode" else "py"}'))
            scope.append((marker_source(client, 'scope-guard') if client != 'claude' else 'claude/commands/scope-guard.md',
                          marker(home, client, 'scope-guard')))
    orchestration = [('opencode/commands/orchestrator.md', marker(home, 'opencode', 'orchestration')),
                     ('opencode/skills/orchestrator', home / ROOTS['opencode'] / 'skills/orchestrator')]
    orchestration.extend(client_roles(home, kit, 'opencode', ('build', 'plan', 'reviewer', 'orchestrator'), budget))
    workers = client_roles(home, kit, 'opencode', ('execute', 'verify', 'debugger'), budget)
    migrate = [('opencode/commands/migrate-check.md', marker(home, 'opencode', 'migrate')),
               ('opencode/skills/migrate-from-cc', home / ROOTS['opencode'] / 'skills/migrate-from-cc')]
    shortcuts = []
    for client in ('claude', 'opencode', 'codex'):
        if client not in clients:
            continue
        for name in ('nr', 'av'):
            rel = 'skills/' + name if client == 'codex' else 'commands/' + name + '.md'
            src = client + '/' + rel if client == 'codex' else 'shared/shortcuts/' + name + '.md'
            shortcuts.append((src, home / ROOTS[client] / rel))
    return [scope, *([orchestration, workers, migrate] if 'opencode' in clients else []), shortcuts]


def manifest_prefix(rows: list[list[str]], count: int) -> str:
    return hashlib.sha256(json.dumps(rows[:count], ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def history_checkpoint(rows: list[list[str]], receipt: dict) -> tuple[int, bool]:
    checkpoint = receipt.get('dashboard_history')
    if checkpoint is None:
        return 0, False
    if not isinstance(checkpoint, dict):
        raise Refusal('Invalid dashboard selection recovery evidence in installation receipt')
    count = checkpoint.get('rows')
    unresolved = checkpoint.get('unresolved')
    if (type(count) is not int or not 0 <= count <= len(rows) or type(unresolved) is not bool
            or checkpoint.get('digest') != manifest_prefix(rows, count)):
        raise Refusal('Dashboard selection recovery evidence conflicts with install manifest')
    return count, unresolved


def p0_receipt_selection(home: Path, kit: Path, rows: list[list[str]], index: int,
                         publication: int, receipt: dict) -> set[str]:
    """Verify a P0 receipt's selection against the historical publication digest."""
    clients = set(receipt.get('dashboard_clients', []))
    if not clients:
        return set()
    provenance = receipt['entries']
    bound = [provenance.get(str(kit / name), {}).get('record') for name in ('dashboard', 'dashboard_app')]
    if not any(rows[offset:offset + 2] == bound for offset in range(len(rows) - 1)):
        return set()
    if rows[index:index + 2] == bound and rows[publication][5] == item_digest(kit / RECEIPT):
        return clients

    # P0 serialized its entire receipt before appending that receipt's owning
    # row. A later receipt can replace the file or an earlier publication can
    # have failed after the append. Only the exact historical receipt digest
    # can establish the first selection in either case. Reconstruct the active
    # records, carrying release labels only for exact retained entries.
    entries = {row[2]: row for row in rows[:publication]}
    active = {dest: {'record': row, 'release': provenance.get(dest, {}).get('release')
                     if provenance.get(dest, {}).get('record') == row else None}
              for dest, row in entries.items() if row[1] != 'retired'
              and dest not in (str(kit / RECEIPT), str(home / '.local/bin/pa2s'))}
    # The old installer used mkstemp (regular file mode 0600) and sorted JSON.
    # There are only fifteen nonempty subsets of the supported clients.
    for count in range(1, len(clients) + 1):
        for subset in combinations(sorted(clients), count):
            document = {'schema': 1, 'entries': active, 'unverified': [], 'dashboard_clients': list(subset)}
            payload = (json.dumps(document, indent=2, sort_keys=True) + '\n').encode()
            record = [['.', stat.S_IFREG, 0o600, hashlib.sha256(payload).hexdigest()]]
            digest = hashlib.sha256(json.dumps(record, separators=(',', ':')).encode()).hexdigest()
            if digest == rows[publication][5]:
                return set(subset)
    return set()


def dashboard_history(home: Path, kit: Path, rows: list[list[str]], receipt: dict,
                      modern_start: int | None = None) -> tuple[set[str], bool]:
    """Prove historical selections only from the reviewed selected-write layouts."""
    checkpoint, unknown = history_checkpoint(rows, receipt)
    known = set(receipt.get('dashboard_clients', [])) if checkpoint else set()
    dashboard = kit / 'dashboard'
    app = kit / 'dashboard_app'
    closing = kit / 'env-migrate.py'
    history = {}
    for index, row in enumerate(rows):
        history.setdefault(Path(row[2]), []).append((index, row))

    def recorded(row, source, dest):
        return (Path(row[2]) == dest and Path(row[3]) == source and row[1] == 'copy'
                and len(row[5]) == 64 and all(char in '0123456789abcdef' for char in row[5]))

    def absent_before(dest, start, end):
        records = history.get(dest, [])
        earlier = [row for index, row in records if index < start]
        if earlier and (earlier[-1][1] != 'retired' or any(row[4] for row in earlier)):
            return False
        later = [(index, row) for index, row in records if index > end]
        if any(start <= index <= end for index, _ in records):
            return False
        backup = kit / 'backups' / dest.relative_to(home)
        for base in (Path(str(dest) + '.bak'), backup):
            if exists(base) or any(base.parent.glob(base.name + '.*')):
                return False
        # A later recorded introduction is not evidence that the asset was
        # already present. A backup or unrecorded existing asset is ambiguous.
        if later:
            return not later[0][1][4] and later[0][1][1] == 'copy'
        return not exists(dest)

    previous_close = -1
    for index, row in enumerate(rows):
        if Path(row[2]) == closing:
            previous_close = index
        if Path(row[2]) != dashboard or row[1] == 'retired':
            continue
        # A verified previous receipt already accounts for this exact prefix.
        # The successful current installer likewise knows its own writes.
        if index < checkpoint or (modern_start is not None and index >= modern_start):
            continue
        source = Path(row[3])
        root = source.parents[2] if tuple(source.parts[-3:]) == ('shared', 'scripts', 'dashboard.py') else None
        if root is None or index + 1 >= len(rows):
            unknown = True
            continue
        app_row = rows[index + 1]
        if not recorded(row, root / 'shared/scripts/dashboard.py', dashboard) or not recorded(app_row, root / 'shared/dashboard', app):
            # Modern source-backed installs have direct skill evidence. Their
            # global asset writes are not copy-mode historical selection evidence.
            if row[1] == 'symlink' and any(r[1] == 'symlink' and Path(r[3]) == root / 'shared/skills/dashboard'
                                          and Path(r[2]) in (marker(home, c, 'dashboard'), home / ROOTS[c] / 'skills/pa2s-dashboard')
                                          for r in rows[index + 2:index + 6] for c in CLIENTS):
                continue
            unknown = True
            continue
        end = next((i for i in range(index + 2, len(rows)) if Path(rows[i][2]) in (closing, dashboard)), len(rows))
        # v9.29 first wrote the dashboard skills and the launcher/inventory
        # before receipt publication. Its app identity is distinct from every
        # reviewed old app, so a later modern invocation cannot retroactively
        # turn an older unbounded dashboard write into a modern one.
        if app_row[5] in V929_APP and row[5] in LEGACY_ENTRY:
            if any(recorded(entry, root / 'shared/skills/dashboard', marker(home, c, 'dashboard'))
                   for c in CLIENTS for entry in rows[index + 2:index + 6]):
                continue
            if (end + 2 < len(rows) and recorded(rows[end], root / 'shared/scripts/env-migrate.py', closing)
                    and recorded(rows[end + 1], root / 'shared/scripts/pa2s.py', kit / 'pa2s')
                    and recorded(rows[end + 2], root / 'shared/scripts/install_inventory.py', kit / 'install_inventory.py')):
                continue
            # A retained v9.29 brand refresh can write the app after the
            # selected closing/launcher rows, before the owned receipt row.
            if (previous_close >= 0 and previous_close + 2 < index
                    and recorded(rows[previous_close], root / 'shared/scripts/env-migrate.py', closing)
                    and recorded(rows[previous_close + 1], root / 'shared/scripts/pa2s.py', kit / 'pa2s')
                    and recorded(rows[previous_close + 2], root / 'shared/scripts/install_inventory.py', kit / 'install_inventory.py')
                    and any(recorded(entry, root / 'shared/scripts/install_inventory.py', kit / RECEIPT)
                            for entry in rows[index + 2:end])):
                continue
        layout = LEGACY_LAYOUTS.get(app_row[5])
        # The P0 dashboard-only tail has no client skill yet. A matching
        # old app or a later launcher by itself is insufficient: require its
        # exact ordered closing and same-source receipt publication boundary.
        if (layout and row[5] in LEGACY_ENTRY and end == index + 2 and end + 3 < len(rows)
                and rows[end][5] in layout.closing
                and tuple(entry[5] for entry in rows[end:end + 3]) in P0_RECEIPT_CLOSINGS
                and recorded(rows[end], root / 'shared/scripts/env-migrate.py', closing)
                and recorded(rows[end + 1], root / 'shared/scripts/pa2s.py', kit / 'pa2s')
                and recorded(rows[end + 2], root / 'shared/scripts/install_inventory.py', kit / 'install_inventory.py')):
            publication = end + 3
            alias = home / '.local/bin/pa2s'
            if rows[publication][1:5] == ['symlink', str(alias), str(kit / 'pa2s'), '']:
                publication += 1
            if (publication < len(rows) and
                    recorded(rows[publication], root / 'shared/scripts/install_inventory.py', kit / RECEIPT)):
                p0_clients = p0_receipt_selection(home, kit, rows, index, publication, receipt)
                if p0_clients:
                    known.update(p0_clients)
                    continue
        if (not layout or row[5] not in LEGACY_ENTRY or end == len(rows)
                or not recorded(rows[end], root / 'shared/scripts/env-migrate.py', closing) or rows[end][5] not in layout.closing):
            unknown = True
            continue
        # Exact optional feature blocks after the dashboard, with their
        # runtime-specific client assets and the historical budget rendering.
        suffix = rows[index + 2:end]
        def complete_suffix(clients, budget):
            offset = 0
            selected_workers = False
            for block in legacy_suffix(home, kit, clients, budget):
                if block and offset + len(block) <= len(suffix) and all(
                        recorded(entry, root / src, dest) for entry, (src, dest) in zip(suffix[offset:], block)):
                    offset += len(block)
                    if block == client_roles(home, kit, 'opencode', ('execute', 'verify', 'debugger'), budget):
                        selected_workers = True
            return offset == len(suffix), selected_workers
        all_suffix = any(complete_suffix(set(CLIENTS), budget)[0] for budget in LEVELS)
        start = previous_close + 1
        batch = rows[start:index]
        def matches(sequence, offset=0):
            return 0 <= offset <= len(batch) - len(sequence) and all(
                recorded(entry, root / src, dest) for entry, (src, dest) in zip(batch[offset:], sequence))
        def locate(sequence):
            return next((pos for pos in range(len(batch)) if matches(sequence, pos)), None)
        def selected(feature):
            return {c for c in CLIENTS if any(recorded(entry, root / marker_source(c, feature), marker(home, c, feature)) for entry in batch)}
        def established_boundary(offset, shared_count):
            # With an earlier installed closing asset, a separate invocation
            # under --on-exist skip can write a fresh selected block but omit
            # its closing row. A later dashboard-only invocation then writes
            # an indistinguishable global pair and closing. Require evidence
            # of backup policy or a complete rewrite of earlier owned shared
            # assets, which a skip invocation would have left in place.
            shared_rows = batch[offset:offset + shared_count]
            if any(entry[4] for entry in shared_rows):
                return True
            if (previous_close < 0 or rows[previous_close][1] == 'retired') and not rows[end][4]:
                return True
            for entry in shared_rows:
                earlier = [old for position, old in history[Path(entry[2])] if position < start + offset]
                if not earlier or earlier[-1][1] == 'retired':
                    return False
            return True
        # Board marker writes are consecutive and immediately precede the
        # dashboard block. Every available client is positive proof.
        board_variants = []
        if not layout.board_helpers or locate([('shared/supervision/store.py', kit / 'supervision/store.py')]) is not None:
            board_variants.append(legacy_board_block(home, kit, set(CLIENTS), layout, True, False))
        if layout.board_helpers:
            if locate(legacy_memory_block(home, kit, set(CLIENTS))[:3]) is not None:
                board_variants.append(legacy_board_block(home, kit, set(CLIENTS), layout, False, True))
            board_variants.append(legacy_board_block(home, kit, set(CLIENTS), layout, False, False))
        if all_suffix:
            complete_board = False
            for sequence in board_variants:
                offset = len(batch) - len(sequence)
                if (matches(sequence, offset) and batch[offset + 1][5] in layout.board_app
                        and established_boundary(offset, 2)):
                    complete_board = True
                    break
            if complete_board:
                known.update(CLIENTS)
                continue
        memory_block = legacy_memory_block(home, kit, set(CLIENTS))
        memory_offset = len(batch) - len(memory_block)
        if (all_suffix and matches(memory_block, memory_offset) and batch[memory_offset + 2][5] in layout.memory
                and established_boundary(memory_offset, 3)):
            known.update(CLIENTS)
            continue
        def complete_intermediate(offset, clients):
            # A failed feature can leave rows before a later invocation writes
            # the dashboard and closing asset. Every intervening row must fit
            # a complete ordered selected block. An abort exactly between
            # features leaves indistinguishable history in these old layouts.
            def first_offset(src, dest):
                return next((i for i in range(offset, len(batch)) if recorded(batch[i], root / src, dest)), len(batch))
            memory = first_offset('shared/scripts/session_recall.py', kit / 'recall') < len(batch)
            supervisor_pos = first_offset('shared/supervision/__init__.py', kit / 'supervision/__init__.py')
            # Supervision alone also writes the verification script, after
            # its block. Only a preceding script is the warnings block.
            warnings = first_offset('shared/scripts/verification_warnings.py', kit / 'verification-warnings/verification_warnings.py') < supervisor_pos
            supervision = supervisor_pos < len(batch)
            for block, anchor in legacy_doc_intermediate(home, kit, clients, layout, memory, warnings, supervision):
                if block and matches(block, offset):
                    if anchor is not None and batch[offset + anchor[0]][5] not in anchor[1]:
                        return False
                    offset += len(block)
            return offset == len(batch)
        doc_clients = selected('doc-harness')
        doc_start = None
        if doc_clients:
            for budget in LEVELS:
                suffix_complete, workers = complete_suffix(doc_clients, budget)
                if suffix_complete:
                    sequence = legacy_doc_block(home, kit, doc_clients, budget, workers)
                    doc_start = next((offset for offset in range(len(batch))
                                      if matches(sequence, offset) and batch[offset][5] in layout.doc_check
                                      and established_boundary(offset, len(DOC_SHARED))
                                      and complete_intermediate(offset + len(sequence), doc_clients)), None)
                    if doc_start is not None:
                        break
        if doc_start is None:
            unknown = True
            continue
        absolute_start = start + doc_start
        # An already-proven dashboard client's possible hidden selection
        # cannot enlarge the cumulative retained set. Every other omitted
        # client must have no evidence of an asset the skip policy hid.
        omitted = set(CLIENTS) - doc_clients - known
        if (selected('board') - doc_clients or selected('memory') - doc_clients or
                any(not absent_before(dest, absolute_start, end) for c in omitted
                    for dest in [marker(home, c, 'doc-harness'), *(dest for _, dest in doc_assets(kit, c))])):
            unknown = True
            continue
        known.update(doc_clients)
    return known, unknown


def dashboard_selection(home: Path, kit: Path, rows: list[list[str]], active: dict, receipt: dict,
                        modern_start: int | None = None) -> tuple[set[str], bool]:
    if kit / 'dashboard' not in active:
        history_checkpoint(rows, receipt)
        return set(), False
    recorded = set(receipt.get('dashboard_clients', []))
    positive = {c for c in CLIENTS for path in (marker(home, c, 'dashboard'), home / ROOTS[c] / 'skills/pa2s-dashboard')
                if path in active and unchanged(path, active[path])}
    historical, unknown = dashboard_history(home, kit, rows, receipt, modern_start)
    clients = (recorded & set(CLIENTS)) | positive | historical
    return clients, not clients or (unknown and clients != set(CLIENTS))


def receipt_owned(kit: Path) -> bool:
    path = kit / RECEIPT
    if not path.is_file() or path.is_symlink() or path.stat().st_uid != os.getuid():
        return False
    digest = item_digest(path)
    # Receipt publication first records the new digest, then replaces the file.
    # If interrupted, the previous receipt remains verifiably owned via its
    # historical manifest row. Never accept bytes not actually recorded.
    return any(row[1] == 'copy' and row[2] == str(path) and row[5] == digest
               for row in manifest_rows(kit / 'installed.tsv'))


def read_receipt(kit: Path, entries: dict[Path, list[str]]) -> dict:
    path = kit / RECEIPT
    if path not in entries or not receipt_owned(kit):
        return {}
    try:
        result = json.loads(path.read_text(encoding='utf-8'))
        if (isinstance(result, dict) and result.get('schema') == 1 and isinstance(result.get('entries'), dict)
                and isinstance(result.get('dashboard_clients', []), list)
                and all(client in CLIENTS for client in result.get('dashboard_clients', []))
                and isinstance(result.get('unverified', []), list)
                and all(isinstance(item, str) for item in result.get('unverified', []))
                and all(isinstance(item, dict) and isinstance(item.get('record'), list)
                        and len(item['record']) == 6 and all(isinstance(field, str) for field in item['record'])
                        and (item.get('release') is None or isinstance(item['release'], str))
                        for item in result['entries'].values())):
            return result
    except (ValueError, TypeError, OSError):
        pass
    return {}


def legacy_moves(home: Path, kit: Path, client: str) -> dict[Path, Path]:
    root = home / ROOTS[client]
    actions = kit / 'actions' / client
    moves = {}

    def add(name, replacement, command=False):
        old = root / ('commands/' + name + '.md' if command else 'skills/' + name)
        moves[old] = replacement

    commands = client in ('claude', 'opencode')
    for name, new in (('doc-create', 'init'), ('ai-new', 'save'), ('ai-resume', 'resume')):
        add(name, root / (f'commands/pa2s-{new}.md' if commands else f'skills/pa2s-{new}'), commands)
    for name, new in (('board', 'board'), ('dashboard', 'dashboard'), ('recall', 'recall'),
                      ('ai-update-features', 'update-features'), ('test-prune', 'test-prune')):
        add(name, root / f'skills/pa2s-{new}')
    if commands:
        add('ai-budget', root / 'commands/pa2s-models.md', True)
        add('ai-help', root / 'skills/pa2s-help', True)
        add('ai-tutorial', root / 'skills/pa2s-tutorial', True)
    if client in ('codex', 'claude'):
        add('supervisor', root / 'skills/pa2s-supervise')
    if client != 'agy':
        for name in ('sc', 'nr', 'av', 'scope-guard', 'verification-warnings'):
            add(name, actions / (name + '.md' if commands else name), commands)
    if client == 'claude':
        add('lead-reminder', actions / 'lead-reminder.md', True)
    if client == 'opencode':
        add('recall', root / 'commands/pa2s-recall.md', True)
        for name in ('orchestrator', 'migrate-check'):
            add(name, actions / f'{name}.md', True)
        for name in ('orchestrator', 'migrate-from-cc'):
            add(name, actions / name)
    return moves


def legacy_router_assets(home, kit, entries):
    command = marker(home, 'claude', 'router')
    script = kit / 'router-hook.py'
    if not any(path in entries and entries[path][1] != 'retired' for path in (command, script)):
        return []
    assets = []
    if marker(home, 'claude', 'doc-harness') not in entries:
        assets.extend(dest for _, dest in client_roles(home, kit, 'claude',
                      ('execute', 'verify', 'reviewer', 'debugger'), 'medium'))
        assets.append(home / ROOTS['claude'] / 'skills/kit-role-rules')
    return [*assets, script, command]


def historical_orchestrator(path: Path, entry: list[str]) -> bool:
    root = Path(__file__).resolve().parents[2]
    opencode = Path.home() / ROOTS['opencode']
    if (entry[1] != 'copy' or entry[5] or not (root / '.git').exists()
            or path not in (opencode / 'commands/orchestrator.md', opencode / 'skills/orchestrator')):
        return False
    relative = 'opencode/' + path.relative_to(opencode).as_posix()
    if not entry[3].endswith('/' + relative) or any(
            parent.is_symlink() for parent in (path.parent, opencode, opencode.parent)):
        return False

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args])

    installed = {}

    def inspect(item):
        info = item.lstat()
        if info.st_uid != os.getuid():
            return False
        name = os.fsencode('opencode/' + item.relative_to(opencode).as_posix())
        if stat.S_ISDIR(info.st_mode):
            installed[name] = None
            return all(inspect(child) for child in item.iterdir())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return False
        installed[name] = (bool(info.st_mode & stat.S_IXUSR), git('hash-object', '--no-filters', str(item)).strip())
        return True

    if not inspect(path):
        return False
    for commit in git('log', '--format=%H', '--', relative).splitlines():
        shipped = {}
        for record in git('ls-tree', '-r', '-t', '-z', commit, '--', relative).split(b'\0'):
            if not record:
                continue
            metadata, name = record.split(b'\t', 1)
            if name != os.fsencode(relative) and not name.startswith(os.fsencode(relative + '/')):
                continue
            mode, kind, oid = metadata.split()
            if mode not in (b'040000', b'100644', b'100755'):
                break
            shipped[name] = None if kind == b'tree' else (mode == b'100755', oid)
        else:
            if shipped == installed:
                return True
    return False


def retire_legacy(kit: Path, expected: set[Path], claude: bool):
    home = Path.home()
    entries = read_manifest(kit / 'installed.tsv')
    if not entries:
        return
    candidates = [old for client in CLIENTS for old, new in legacy_moves(home, kit, client).items()
                  if new in expected]
    if claude:
        candidates.extend(legacy_router_assets(home, kit, entries))
    for path in candidates:
        entry = entries.get(path)
        if path in expected or not entry or entry[1] == 'retired':
            continue
        source = Path(__file__).absolute()
        if exists(path) and not unchanged(path, entry):
            if not historical_orchestrator(path, entry):
                raise asset_conflict(path)
            if not entry[4]:
                source = Path(entry[3])
        print(source, path, sep='\t')


def declared_pairs(home: Path, entries: dict[Path, list[str]]) -> dict[str, list[str]]:
    pairs = {}
    kit = home / '.config/pa2s'
    for client in CLIENTS:
        moves = legacy_moves(home, kit, client)
        pairs[client] = sorted(feature for feature in MARKERS[client] if feature != 'router'
                               and ((old := marker(home, client, feature)) in entries or moves.get(old) in entries))
    return pairs


def checkout_root(link: Path) -> Path | None:
    for parent in link.parents:
        if (parent / 'install.sh').is_file() and (parent / '.git').exists():
            return parent
    return None


def source_observation(roots: set[Path]) -> dict:
    if len(roots) != 1:
        return {'revision': None, 'dirty': None, 'checkout': None}
    root = next(iter(roots))
    try:
        def git(*args):
            return subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, check=True,
                                  env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}).stdout.strip()
        return {'checkout': str(root), 'revision': git('rev-parse', 'HEAD'),
                'dirty': bool(git('status', '--porcelain', '--untracked-files=normal'))}
    except (OSError, subprocess.CalledProcessError):
        return {'checkout': str(root), 'revision': None, 'dirty': None}


def asset_release(path: Path, entry: list[str], receipt: dict, active: dict, kit: Path) -> str | None:
    previous = receipt.get('entries', {}).get(str(path), {})
    release = previous.get('release')
    if previous.get('record') == entry:
        return release
    old = previous.get('record', [])
    if not release or len(old) != 6 or old[1] != entry[1] or old[4] != entry[4] or path.suffix != '.md':
        return None
    # Budget updates append new agent manifest rows. Refresh of a tier keeps
    # its original source, while a copy-mode tier switch records a verified
    # installed rendering as the new live agent's source.
    old_source, new_source = Path(old[3]), Path(entry[3])
    levels = ('low', 'medium', 'high')
    if (path.parent.name == 'agents' or path.parent.name in levels) and (
            old_source.name == new_source.name == path.name and
            old_source.parent.name in levels and new_source.parent.name in levels and
            old_source.parent.parent == new_source.parent.parent and
            old_source.parent.parent.name == 'agents' and unchanged(path, entry)):
        return release
    for runtime in ('claude', 'opencode'):
        runtime_root = kit / 'agents' / runtime
        if (new_source in active and new_source.parent.parent == runtime_root
                and new_source.parent.name in levels and new_source.name == path.name
                and path == kit.parent.parent / ROOTS[runtime] / 'agents' / path.name
                and unchanged(path, entry) and unchanged(new_source, active[new_source])
                and same_content(new_source, path)
                and asset_release(new_source, active[new_source], receipt, active, kit) == release):
            return release
    return None


def observe(home: Path, kit: Path | None = None) -> dict:
    """Return local facts; does not initialize, migrate or import anything."""
    kit = kit or home / '.config/pa2s'
    manifest = kit / 'installed.tsv'
    result = {'mode': 'unknown', 'version': 'unknown', 'release': None, 'clients': [], 'features': [],
              'pairs': {}, 'global_features': [], 'dashboard_clients': [], 'selection_known': False,
              'issues': [], 'issue_codes': [], 'source': None, 'source_backed': (kit / 'pa2s').is_symlink()}

    def issue(code, message):
        result['issue_codes'].append(code)
        result['issues'].append(message)

    try:
        rows = manifest_rows(manifest)
        entries = effective_entries(rows)
        receipt = read_receipt(kit, entries)
        invalid_receipt = exists(kit / RECEIPT) and not receipt
        if invalid_receipt:
            issue('receipt-unverified', 'Installation receipt is malformed, modified or foreign; version cannot be established')
        try:
            history_checkpoint(rows, receipt)
        except Refusal as error:
            invalid_receipt = True
            receipt = {}
            issue('receipt-unverified', str(error))
        alias = home / '.local/bin/pa2s'
        ignored = {kit / RECEIPT, alias}
        active = {path: entry for path, entry in entries.items() if entry[1] != 'retired' and path not in ignored}
        result['source_backed'] = result['source_backed'] or any(entry[1] == 'symlink' for entry in active.values())
        if any(not path.is_relative_to(home) for path in active):
            raise Refusal('Manifest contains an unrecognized destination outside the installation home')
        pairs = declared_pairs(home, active)
        globals_ = sorted(feature for feature, rel in GLOBAL_MARKERS.items() if kit / rel in active)
        dashboard_clients, dashboard_unknown = dashboard_selection(home, kit, rows, active, receipt)
        dashboard_clients = sorted(dashboard_clients)
        if (not pairs['claude'] and 'claude' not in dashboard_clients and
                (kit / 'router-hook.py' in entries or marker(home, 'claude', 'router') in entries)):
            pairs['claude'] = ['maintenance']
        result.update(pairs=pairs, global_features=globals_, dashboard_clients=dashboard_clients,
                      clients=[c for c in CLIENTS if pairs[c] or c in dashboard_clients],
                      features=sorted(set(globals_).union(*(set(f) for f in pairs.values()))))
        if not active:
            issue('no-assets', 'No installed assets are recorded')
            return result
        result['selection_known'] = bool(result['features']) and not invalid_receipt
        if dashboard_unknown:
            # Older dashboard installs had no client-specific assets. A future
            # target may introduce them, so selection cannot be safely guessed.
            result['selection_known'] = False
            issue('dashboard-selection-unknown', 'Dashboard client selection predates installation provenance; specify it explicitly')
        states, roots, releases = set(), set(), set()
        superseded = {Path(row[2]) for row in rows} - set(entries)
        partial = bool(set(receipt.get('unverified', [])) - {str(path) for path in superseded})
        if partial:
            result['selection_known'] = False
            issue('previous-partial-install', 'An earlier install preserved missing or unverified assets; explicit recovery is required')
        partial = partial or invalid_receipt
        for path, entry in active.items():
            if not unchanged(path, entry):
                partial = True
                issue('asset-changed', 'Missing or changed installed asset: ' + str(path.relative_to(home) if path.is_relative_to(home) else path))
                continue
            if entry[1] == 'symlink':
                if not path.exists():
                    partial = True
                    issue('source-broken', 'Broken source-backed installed asset: ' + str(path.relative_to(home)))
                root = checkout_root(Path(entry[3]))
                if root is None:
                    partial = True
                    issue('source-unavailable', 'Source checkout unavailable for a recorded symlink asset')
                else:
                    roots.add(root)
                states.add('symlink')
            else:
                # Explicit copy exceptions are part of source-backed installs.
                forced = (path.is_relative_to(home / '.codex/agents') or
                          path.parent == kit / 'supervision' and (path.name.startswith('goal_') or path.name in ('goal.service', 'codex_transport.py')) or
                          path == kit / 'agy-AGENTS.block.sha256')
                if not forced:
                    states.add('copy')
                if path != kit / 'agy-AGENTS.block.sha256':
                    releases.add(asset_release(path, entry, receipt, active, kit))
        if len(states) == 1 and not (states == {'symlink'} and len(roots) != 1):
            result['mode'] = next(iter(states))
        elif states:
            result['mode'] = 'mixed'
        if result['mode'] == 'symlink':
            result['source'] = source_observation(roots)
            revision = result['source']['revision']
            if revision and not partial:
                result['version'] = revision + (' (dirty)' if result['source']['dirty'] else '')
        elif result['mode'] == 'copy':
            if len(releases) == 1 and None not in releases and not partial:
                result['release'] = result['version'] = next(iter(releases))
            elif len(releases) > 1 or partial:
                result['version'] = 'mixed'
        if result['mode'] not in ('copy', 'symlink'):
            result['selection_known'] = False
            issue('mode-unknown', 'Cannot establish one installation mode')
    except (OSError, ValueError, Refusal) as error:
        result['selection_known'] = False
        issue('inventory-unreadable', str(error))
    return result


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append_record(kit: Path, mode: str, dest: Path, source: Path, digest: str = '', backup: str = '') -> None:
    manifest = kit / 'installed.tsv'
    manifest_rows(manifest)
    before = manifest.read_bytes() if manifest.exists() else b''
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    line = f'{now}\t{mode}\t{dest}\t{source}\t{backup}\t{digest}\n'.encode('utf-8')
    fd, name = tempfile.mkstemp(prefix='.installed.', dir=kit)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(before + line)
            if manifest.exists():
                os.fchmod(stream.fileno(), stat.S_IMODE(manifest.stat().st_mode))
            stream.flush()
            os.fsync(stream.fileno())
        if (manifest.read_bytes() if manifest.exists() else b'') != before:
            raise Refusal('Install manifest changed while recording an asset; retry')
        os.replace(tmp, manifest)
        sync_directory(kit)
    finally:
        tmp.unlink(missing_ok=True)


def publish(kit: Path, source: Path, start_line: int, release: str, dashboard_clients: list[str], expected: list[Path],
            resolve_legacy_dashboard: bool = False, account_dashboard_fence: bool = False) -> None:
    path = kit / RECEIPT
    manifest = kit / 'installed.tsv'
    rows = manifest_rows(manifest)
    entries = effective_entries(rows)
    if exists(path) and not receipt_owned(kit):
        print('PA²S inventory: preserving unowned installation.json; version unknown.', file=sys.stderr)
        return
    original_digest = item_digest(path) if exists(path) else None
    previous = read_receipt(kit, entries)
    if exists(path) and not previous:
        raise Refusal('Installation receipt is malformed; preserve it and resolve the receipt before retrying')
    # Only entries actually written during this successful installer run receive
    # its identity. Interrupted or skipped writes cannot certify a release.
    installed_now = {Path(row.split('\t')[2]) for row in manifest.read_text().splitlines()[start_line:]}
    active = {p: e for p, e in entries.items() if e[1] != 'retired' and p != path}
    provenance = {}
    for dest, entry in active.items():
        if dest == Path.home() / '.local/bin/pa2s' or not unchanged(dest, entry):
            continue
        label = (release or None) if dest in installed_now else asset_release(dest, entry, previous, active, kit)
        provenance[str(dest)] = {'record': entry, 'release': label}
    raw = {Path(row[2]): row for row in rows}
    superseded = set(raw) - set(entries)
    unverified = set(previous.get('unverified', [])) - {str(dest) for dest in (*expected, *superseded)}
    unverified -= {str(dest) for dest, entry in entries.items() if entry[1] == 'retired'}
    unverified.update(str(dest) for dest in expected if dest not in active or not unchanged(dest, active[dest]))
    known, unresolved = dashboard_selection(Path.home(), kit, rows, active, previous, start_line)
    verified = {c for c in dashboard_clients if (dashboard_path := Path.home() / ROOTS[c] / 'skills/pa2s-dashboard') in active
                and unchanged(dashboard_path, active[dashboard_path])}
    document = {'schema': 1, 'entries': provenance, 'unverified': sorted(unverified),
                'dashboard_clients': sorted(known | verified)}
    if (resolve_legacy_dashboard and verified == set(dashboard_clients) and verified
            and all(dest in active and unchanged(dest, active[dest]) for dest in expected)):
        unresolved = False
    launcher = active.get(kit / 'pa2s')
    if account_dashboard_fence or (launcher and launcher[1] == 'copy'):
        document['dashboard_history'] = {'rows': len(rows), 'digest': manifest_prefix(rows, len(rows)),
                                         'unresolved': unresolved}
    elif 'dashboard_history' in previous:
        document['dashboard_history'] = previous['dashboard_history']
    fd, name = tempfile.mkstemp(prefix='.installation.', dir=kit)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(document, stream, indent=2, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        if (item_digest(path) if exists(path) else None) != original_digest:
            raise Refusal('installation provenance changed during installation; preserved')
        append_record(kit, 'copy', path, source, item_digest(tmp))
        if original_digest is not None:
            if not receipt_owned(kit) or item_digest(path) != original_digest:
                raise Refusal('installation provenance changed during publication; preserved')
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
        sync_directory(kit)
    finally:
        tmp.unlink(missing_ok=True)


def alias_destination(home: Path, kit: Path, entries: dict) -> tuple[bool, str | None]:
    """Whether the PATH alias can be created, and why it may be unavailable."""
    canonical = kit / 'pa2s'
    directory = home / '.local/bin'
    alias = directory / 'pa2s'
    path_dirs = [Path(p) for p in os.environ.get('PATH', '').split(os.pathsep) if p.startswith('/')]
    if directory not in path_dirs or not directory.is_dir() or directory.is_symlink():
        return False, 'no suitable durable PATH entry'
    for p in (home / '.local', directory):
        if (p.is_symlink() or p.stat().st_uid != os.getuid() or p.stat().st_mode & stat.S_IWOTH
                or not os.access(p, os.W_OK | os.X_OK)):
            return False, 'unsafe PATH destination'
    for p in path_dirs[:path_dirs.index(directory)]:
        if (p / 'pa2s').is_file() and os.access(p / 'pa2s', os.X_OK):
            return False, 'an earlier PATH command shadows the launcher'
    if exists(alias):
        if alias in entries and entries[alias][1] == 'symlink' and unchanged(alias, entries[alias]) and os.readlink(alias) == str(canonical):
            return False, None
        return False, 'a foreign pa2s command was preserved'
    return True, None


def install_alias(home: Path, kit: Path) -> None:
    canonical = kit / 'pa2s'
    entries = read_manifest(kit / 'installed.tsv')
    fallback = f'Use {canonical} directly; put a user-owned ~/.local/bin on PATH to use pa2s.'
    if canonical not in entries or not unchanged(canonical, entries[canonical]) or not canonical.is_file():
        print(f'PA²S: maintenance launcher unavailable at {canonical}; preserved foreign content. Resolve it and retry the installer.', file=sys.stderr)
        return
    create, reason = alias_destination(home, kit, entries)
    if reason:
        print(f'PA²S: {reason}. {fallback}')
    if not create:
        return
    alias = home / '.local/bin/pa2s'
    try:
        alias.symlink_to(canonical)
    except FileExistsError:
        print(f'PA²S: PATH destination changed; left in place. {fallback}')
        return
    append_record(kit, 'symlink', alias, canonical)


def groups(inventory: dict) -> list[tuple[str, str]]:
    if not inventory['selection_known']:
        known = groups({**inventory, 'selection_known': True}) if inventory['pairs'] else []
        instructions = ['Installed selection is inconclusive.', *inventory['issues']]
        if known:
            instructions.append('Recorded selections (retain these exact groups):')
            instructions.extend('  ' + shlex.join(['--clients', clients, '--features', features]) for clients, features in known)
        if 'dashboard-selection-unknown' in inventory['issue_codes']:
            instructions.extend(['Confirm the dashboard clients and replace CHOOSE_CLIENTS in this preview:',
                                 '  ' + explicit_bootstrap_command('--clients', 'CHOOSE_CLIENTS', '--features', 'dashboard', '--yes', '--dry-run'),
                                 'Repeat without --dry-run to confirm that selection, then retry the preserving preview:'])
        else:
            instructions.append('Keep changed or foreign assets in a separate safe location. Restore exact recorded assets and the receipt if possible, or confirm the retained client and feature selections for an explicit bootstrap.')
        instructions.extend(['  ' + maintenance_command('status'), '  ' + retry_command(dry_run=True)])
        raise UpdateRefusal('\n'.join(instructions))
    mapping = {}
    for client in CLIENTS:
        features = set(inventory['pairs'][client]) - {'dashboard'}
        if client in inventory['dashboard_clients']:
            features.add('dashboard')
        if features:
            mapping.setdefault(','.join(sorted(features)), []).append(client)
    return [(','.join(clients), features) for features, clients in mapping.items()]


def installer_command(source: Path, clients: str, features: str) -> list[str]:
    return ['bash', str(source / 'install.sh'), '--environment', clients, '--features', features,
            '--mode', 'copy', '--on-exist', 'backup', '--yes', '--owned-update']


def retry_command(dry_run=False, retire_assets=None):
    entry = os.environ.get('PA2S_UPDATE_ENTRY')
    ref = os.environ.get('PA2S_UPDATE_REF') or os.environ.get('PA2S_REF')
    args = ['update'] if entry else ['--preserve-installed']
    if ref:
        args.extend(('--ref', ref))
    if os.environ.get('PA2S_UPDATE_YES') == '1':
        args.append('--yes')
    if retire_assets is None:
        retire_assets = os.environ.get('PA2S_UPDATE_RETIRE_ASSETS', '').splitlines()
    for path in retire_assets:
        args.extend(('--retire-asset', str(path)))
    if dry_run:
        args.append('--dry-run')
    if entry:
        return shlex.join(['pa2s', *args])
    return 'curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- ' + shlex.join(args)


def maintenance_command(*args):
    if os.environ.get('PA2S_PUBLIC_MAINTENANCE') == '1':
        return shlex.join(['pa2s', *args])
    return 'curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- ' + shlex.join(['--maintenance', *args])


def recovery_steps(action, *, retire_assets=None):
    return (f'{action}\nThen inspect the installation and preview the preserving update:\n'
            f'  {maintenance_command("status")}\n  {retry_command(dry_run=True, retire_assets=retire_assets)}\n'
            'Apply only after the preview reports the intended selections and no unresolved conflicts.')


def recovery_refusal(message, action, *, retire_assets=None):
    return UpdateRefusal(f'{message}\n{recovery_steps(action, retire_assets=retire_assets)}')


def asset_conflict(path):
    return recovery_refusal(
        f'Update refused; modified or foreign asset: {path}.',
        'Move the conflicting asset to a safe new location outside the PA²S installation directories, '
        'or save a separate copy and restore the exact recorded asset at its original path. Keep existing backups.'
    )


def explicit_bootstrap_command(*args):
    ref = os.environ.get('PA2S_UPDATE_REF') or os.environ.get('PA2S_REF')
    options = ['--ref', ref] if ref else []
    return ('curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- '
            + shlex.join([*options, *args]))


def run_installer(command, phase, env, *, capture=False, extra=(), pass_fds=()):
    client = command[command.index('--environment') + 1]
    label = {
        'inventory': f'Planning retained assets for {client}',
        'preflight': f'Checking update prerequisites for {client}',
        'apply': f'Installing and verifying {client}',
    }[phase]
    print(f'PA²S: {label}...', file=sys.stderr, flush=True)
    finished = threading.Event()
    started = time.monotonic()

    def report_progress():
        while not finished.wait(10):
            elapsed = int(time.monotonic() - started)
            print(f'PA²S: Still working: {label} ({elapsed}s elapsed).', file=sys.stderr, flush=True)

    reporter = threading.Thread(target=report_progress, daemon=True)
    reporter.start()
    try:
        result = subprocess.run([*command, *extra], stdin=subprocess.DEVNULL, env=env,
                                pass_fds=pass_fds, capture_output=capture, text=capture, check=False)
    finally:
        finished.set()
        reporter.join()
    if result.returncode:
        if capture:
            diagnostics = [row for row in result.stdout.splitlines() if not row.startswith(('PA2S-INVENTORY\t', 'PA2S-RETIRABLE\t'))]
            if diagnostics:
                print('\n'.join(diagnostics), file=sys.stderr)
            if result.stderr:
                print(result.stderr.rstrip(), file=sys.stderr)
        raise UpdateRefusal(f'{client} update {phase} failed (exit {result.returncode}). Follow the recovery action above, then retry:\n  {retry_command()}')
    return result


def dashboard_module(source, kit):
    sys.path.insert(0, str(source / 'shared'))
    from dashboard import server
    server._ENTRY_PATH = str(kit / 'dashboard')
    return server


def verify_dashboard_assets(kit):
    entries = effective_entries(manifest_rows(kit / 'installed.tsv'))
    for path in (kit / 'dashboard', kit / 'dashboard_app'):
        entry = entries.get(path)
        if not entry or entry[1] != 'copy' or not unchanged(path, entry):
            raise asset_conflict(path)


def dashboard_fence_path(kit):
    return kit / '.dashboard-launcher-update'


def checked_private_file(path):
    st = path.lstat()
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1


def fence_conflict(path):
    return recovery_refusal(f'Dashboard launcher recovery is pending; conflicting recovery files at {path}.',
                            'Preserve the recovery files and conflicting assets separately. Restore the verified original launcher or receipt from a known good copy before retrying.')


def read_dashboard_fence(kit):
    root = dashboard_fence_path(kit)
    if not exists(root):
        return None
    try:
        info = root.lstat()
        record = root / 'record.json'
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700
                or not checked_private_file(record) or stat.S_IMODE(record.stat().st_mode) != 0o600
                or {path.name for path in root.iterdir()} - {'record.json', 'old', 'next'}):
            raise fence_conflict(root)
        state = json.loads(record.read_text(encoding='utf-8'))
        original = state['original']
        digest = state['target_digest']
        rows = manifest_rows(kit / 'installed.tsv')
        start = state['start_line']
        if (set(state) != {'original', 'target_digest', 'source', 'start_line', 'prefix', 'release'} or not isinstance(original, list)
                or len(original) != 6 or original[1] != 'copy' or original[2] != str(kit / 'dashboard')
                or not original[5] or not isinstance(digest, str) or len(digest) != 64
                or not Path(state['source']).is_absolute() or not isinstance(state['release'], str)
                or type(start) is not int or not 1 <= start <= len(rows) or original not in rows[:start]
                or state['prefix'] != manifest_prefix(rows, start)):
            raise fence_conflict(root)
        for row in rows[start:]:
            if (row[2] == str(kit / 'dashboard') and row[1] == 'copy' and row[3] == state['source']
                    and row[4] == original[4] and row[5] == digest):
                continue
            if row[2] != str(kit / RECEIPT) or row[1] != 'copy':
                raise fence_conflict(root)
        for name, expected in (('old', original[5]), ('next', digest)):
            path = root / name
            if exists(path) and (not checked_private_file(path) or item_digest(path) != expected):
                raise fence_conflict(root)
        return state
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise fence_conflict(root) from error


def recover_dashboard_fence(kit, *, dry_run=False):
    state = read_dashboard_fence(kit)
    if state is None:
        return False
    root = dashboard_fence_path(kit)
    launcher = kit / 'dashboard'
    current = effective_entries(manifest_rows(kit / 'installed.tsv')).get(launcher)
    original = state['original']
    old = root / 'old'
    current_old = current == original and unchanged(launcher, original)
    current_new = (current and current[1] == 'copy' and current[5] == state['target_digest']
                   and unchanged(launcher, current))
    restore_old = (current == original and exists(old) and (not exists(launcher) or
                   (checked_private_file(launcher) and item_digest(launcher) == state['target_digest'])))
    if not (current_old or current_new or restore_old):
        raise fence_conflict(root)
    rows = manifest_rows(kit / 'installed.tsv')
    previous = read_receipt(kit, effective_entries(rows))
    if exists(kit / RECEIPT) and not previous:
        raise fence_conflict(root)
    checkpoint, _ = history_checkpoint(rows, previous)
    if dry_run:
        print('A previous dashboard launcher transition was interrupted. The actual update restores the verified launcher before continuing. No files were written.')
        return True
    if current_new and not current_old:
        if checkpoint <= state['start_line'] or previous.get('entries', {}).get(str(launcher), {}).get('record') != current:
            publish(kit, Path(state['source']).parent / 'install_inventory.py', state['start_line'],
                    state['release'], [], [launcher], account_dashboard_fence=True)
            rows = manifest_rows(kit / 'installed.tsv')
            receipt = read_receipt(kit, effective_entries(rows))
            checkpoint, _ = history_checkpoint(rows, receipt)
            if checkpoint <= state['start_line'] or receipt.get('entries', {}).get(str(launcher), {}).get('record') != current:
                raise fence_conflict(root)
    elif not current_old and restore_old:
        os.replace(old, launcher)
        sync_directory(root)
        sync_directory(kit)
    cleanup = Path(tempfile.mkdtemp(prefix='.dashboard-launcher-cleanup.', dir=kit))
    cleanup.rmdir()
    os.rename(root, cleanup)
    sync_directory(kit)
    for path in (cleanup / 'old', cleanup / 'next', cleanup / 'record.json'):
        path.unlink(missing_ok=True)
    cleanup.rmdir()
    sync_directory(kit)
    return True


def publish_dashboard_fence(kit, source):
    verify_dashboard_assets(kit)
    launcher = kit / 'dashboard'
    rows = manifest_rows(kit / 'installed.tsv')
    entry = effective_entries(rows)[launcher]
    if same_content(source, launcher) and os.access(launcher, os.X_OK):
        return
    root = dashboard_fence_path(kit)
    with tempfile.TemporaryDirectory(prefix='.dashboard-launcher-txn.', dir=kit) as directory:
        staging = Path(directory)
        staged = staging / 'next'
        shutil.copyfile(source, staged)
        mask = os.umask(0)
        os.umask(mask)
        staged.chmod(stat.S_IMODE(source.stat().st_mode) & ~mask)
        with staged.open('rb') as stream:
            os.fsync(stream.fileno())
        digest = item_digest(staged)
        metadata = {'original': entry, 'target_digest': digest, 'source': str(source),
                    'start_line': len(rows), 'prefix': manifest_prefix(rows, len(rows)),
                    'release': os.environ.get('PA2S_INSTALL_RELEASE') or ''}
        fd = os.open(staging / 'record.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(metadata, stream)
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(staging)
        if exists(root):
            raise fence_conflict(root)
        os.rename(staging, root)
        sync_directory(kit)
        try:
            if not unchanged(launcher, entry):
                raise fence_conflict(root)
            os.rename(launcher, root / 'old')
            sync_directory(root)
            sync_directory(kit)
            os.rename(root / 'next', launcher)
            sync_directory(root)
            sync_directory(kit)
            append_record(kit, 'copy', launcher, source, digest, entry[4])
        finally:
            recover_dashboard_fence(kit)


def read_dashboard_recovery(path, server):
    if not exists(path):
        return []
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or stat.S_IMODE(st.st_mode) != 0o600:
        raise Refusal('Dashboard recovery record is not a private regular file. Preserve it and resolve its ownership before retrying.')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise Refusal('Dashboard recovery record is unreadable. Preserve it and resolve the reported recovery state before retrying.') from None
    if not isinstance(data, list) or not data:
        raise Refusal('Dashboard recovery record is invalid. Preserve it and resolve it before retrying.')
    for record in data:
        if (not isinstance(record, dict) or set(record) != {'pid', 'start_ticks', 'options'}
                or type(record['pid']) is not int or record['pid'] <= 0
                or type(record['start_ticks']) is not int or record['start_ticks'] <= 0):
            raise Refusal('Dashboard recovery record is invalid. Preserve it and resolve it before retrying.')
        item = record['options']
        if not isinstance(item, dict) or set(item) != {'dash_home', 'host', 'port', 'board_home', 'supervision_state_dirs', 'routing'}:
            raise Refusal('Dashboard recovery record is invalid. Preserve it and resolve it before retrying.')
        routing = item['routing']
        if (item['host'] != '127.0.0.1' or type(item['port']) is not int or not 1 <= item['port'] <= 65535
                or not isinstance(item['supervision_state_dirs'], list) or not isinstance(routing, dict)
                or set(routing) != server._ROUTING_KEYS
                or any(value is not None and (not isinstance(value, str) or '\0' in value) for value in routing.values())
                or not isinstance(routing['PATH'], str) or any(not Path(part).is_absolute() for part in routing['PATH'].split(os.pathsep))):
            raise Refusal('Dashboard recovery record is invalid. Preserve it and resolve it before retrying.')
        for value in [item['dash_home'], item['board_home'], *item['supervision_state_dirs'],
                      *(value for key, value in routing.items() if key != 'PATH' and value is not None)]:
            if not isinstance(value, str) or not Path(value).is_absolute():
                raise Refusal('Dashboard recovery record contains an invalid path. Preserve it and resolve it before retrying.')
        item['dash_home'] = server.dash_data.assert_no_symlinks(item['dash_home'])
    if len({item['options']['dash_home'] for item in data}) != len(data):
        raise Refusal('Dashboard recovery record contains duplicate homes. Preserve it and resolve it before retrying.')
    return data


def write_dashboard_recovery(path, records):
    if not records:
        path.unlink(missing_ok=True)
        sync_directory(path.parent)
        return
    fd, name = tempfile.mkstemp(prefix='.dashboard-update.', dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump([{**item, 'options': {**item['options'], 'dash_home': str(item['options']['dash_home'])}}
                       for item in records], stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        sync_directory(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def dashboard_snapshot(server, kit):
    try:
        current = server.upgrade_snapshot(kit / 'dashboard')
        if current:
            verify_dashboard_assets(kit)
        return current
    except (OSError, ValueError) as error:
        raise Refusal(f'Cannot establish dashboard upgrade safety: {error}. Inspect dashboard status in your terminal, resolve the reported problem, then retry:\n  {maintenance_command("dashboard", "status")}\n  {retry_command()}') from None


def restore_dashboards(server, kit, journal, records, lock_fd):
    if not records:
        return
    try:
        verify_dashboard_assets(kit)
        for record in list(records):
            options = record['options']
            home = options['dash_home']
            info = server._read_server_info(home)
            if server._is_live_server(info, home):
                if server._recovery_options(info, home) != options:
                    raise Refusal('Another dashboard is running with different options; it was left running')
            else:
                routing = options['routing']
                launcher_source = Path(server.__file__).parents[1] / 'scripts/dashboard.py'
                pass_lock = lock_fd if same_content(launcher_source, kit / 'dashboard') else None
                with redirect_stdout(io.StringIO()) as output:
                    server.start_daemon(**{key: value for key, value in options.items() if key != 'routing'},
                                        env=server._recovery_environment(routing), json_mode=True, update_lock_fd=pass_lock)
                ready = json.loads(output.getvalue())
                print(f"Dashboard restarted at {ready['url']} (pid {ready['pid']}). Existing browser sessions have expired.", flush=True)
                try:
                    with open('/dev/tty', 'w', encoding='utf-8') as terminal:
                        print(f"Dashboard login token for {ready['url']}: {ready['token']}", file=terminal, flush=True)
                except OSError:
                    print('For a new login token, run in your own terminal:\n  ' + maintenance_command('dashboard', '--dashboard-home', str(home), 'restart'))
                info = server._read_server_info(home)
                if not server._is_live_server(info, home) or server._recovery_options(info, home) != options:
                    raise Refusal('Dashboard restart could not be verified')
            records.remove(record)
            write_dashboard_recovery(journal, records)
    except (OSError, ValueError, RuntimeError) as error:
        raise Refusal(f'Dashboard recovery is pending: {error}. Resolve the reported dashboard or installation state, then retry the update to restore it:\n  {retry_command()}') from None


@contextmanager
def managed_dashboard_update(server, kit, initial, journal, pending, lock_fd, launcher_source):
    if server is None:
        yield lambda: None
        return
    current = dashboard_snapshot(server, kit)
    if current != initial or read_dashboard_recovery(journal, server) != pending:
        raise Refusal(f'Dashboard changed during update preflight. Wait for startup or shutdown to finish, then retry:\n  {retry_command()}')
    records = list(pending)
    locked = set()

    def remember(instances):
        for item in instances:
            options = item['options']
            existing = next((value for value in records if value['options']['dash_home'] == item['home']), None)
            if existing and existing['options'] != options:
                raise Refusal('A dashboard recovery record conflicts with a running instance. Resolve its configuration before retrying.')
            if existing is None:
                records.append({'pid': item['info']['pid'], 'start_ticks': item['info']['start_ticks'], 'options': options})
        if records:
            write_dashboard_recovery(journal, records)

    remember(current)
    try:
        publish_dashboard_fence(kit, launcher_source)
        current = dashboard_snapshot(server, kit)
        remember(current)
        with ExitStack() as locks:
            def suspend(instances):
                for item in instances:
                    home, info = item['home'], item['info']
                    if home in locked:
                        raise Refusal('A dashboard bypassed its startup lock during the update. Wait for it to stop and retry.')
                    with server._instance_lock(home):
                        if server._read_server_info(home) != info or not server._is_live_server(info, home):
                            raise Refusal('Dashboard changed before suspension. Wait for startup or shutdown to finish and retry.')
                        server._signal_owned_server(info, home)
                    server._wait_stopped(info, home, 5.0)
                for record in sorted(records, key=lambda value: value['options']['dash_home']):
                    home = record['options']['dash_home']
                    if home in locked:
                        continue
                    locks.enter_context(server._instance_lock(home))
                    locked.add(home)
                    if server._is_live_server(server._read_server_info(home), home):
                        raise Refusal('A dashboard started during suspension. Wait for it to stop and retry.')

            def reconcile():
                unexpected = dashboard_snapshot(server, kit)
                if unexpected:
                    print('A dashboard started during the update. It will be restarted with the refreshed code.', flush=True)
                    remember(unexpected)
                    suspend(unexpected)
                    if dashboard_snapshot(server, kit):
                        raise Refusal('Dashboard startup continued during the update. Wait for it to stop and retry.')
                    raise Refusal(f'Dashboard startup bypassed the update lock. The verified instance was suspended for recovery; retry after resolving that concurrent startup:\n  {retry_command()}')

            suspend(current)
            if dashboard_snapshot(server, kit):
                raise Refusal('A new dashboard started during update preflight. Wait for startup to finish and retry.')
            try:
                yield reconcile
            except BaseException as original:
                try:
                    reconcile()
                except (OSError, ValueError, RuntimeError) as error:
                    raise Refusal(f'{original}\n{error}') from None
                raise
    except BaseException as original:
        try:
            restore_dashboards(server, kit, journal, records, lock_fd)
        except (OSError, ValueError, RuntimeError) as recovery:
            raise Refusal(f'{original}\n{recovery}') from None
        raise
    else:
        restore_dashboards(server, kit, journal, records, lock_fd)


def planned_paths(command: list[str], kit: Path) -> tuple[dict[Path, Path], set[Path]]:
    budget = kit / 'budget'
    level = budget.read_text().strip() if budget.is_file() else 'medium'
    environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PA2S_INVENTORY_BUDGET': level}
    environment.pop('PA2S_PREVIEW', None)
    process = run_installer(command, 'inventory', environment, capture=True, extra=['--path-inventory'])
    results = {}
    retirement = set()
    for row in process.stdout.splitlines():
        if row.startswith('PA2S-INVENTORY\t'):
            _, source, dest = row.split('\t')
            results[Path(dest)] = Path(source)
        elif row.startswith('PA2S-RETIRABLE\t'):
            _, _, dest = row.split('\t')
            retirement.add(Path(dest))
    return results, retirement


def same_content(source: Path, dest: Path) -> bool:
    if source.is_symlink() or dest.is_symlink():
        return source.is_symlink() and dest.is_symlink() and os.readlink(source) == os.readlink(dest)
    if source.is_file() and dest.is_file():
        return source.read_bytes() == dest.read_bytes()
    if source.is_dir() and dest.is_dir():
        left = {p.name: p for p in source.iterdir() if p.name != '__pycache__'}
        right = {p.name: p for p in dest.iterdir() if p.name != '__pycache__'}
        return left.keys() == right.keys() and all(same_content(left[name], right[name]) for name in left)
    return False



def update(source: Path, kit: Path, dry_run: bool, explicit_retire: tuple[Path, ...] = ()) -> None:
    source = source.absolute()
    if exists(dashboard_fence_path(kit)):
        if dry_run:
            recover_dashboard_fence(kit, dry_run=True)
            print('Recover and continue by running:\n  ' + retry_command())
            return
        sys.path.insert(0, str(source / 'shared/scripts'))
        from budget_cron import budget_lock
        with budget_lock(kit):
            recover_dashboard_fence(kit)
    receipt_path = kit / RECEIPT
    if exists(receipt_path) and not receipt_owned(kit):
        raise asset_conflict(receipt_path)
    inventory = observe(Path.home(), kit)
    if inventory['mode'] != 'copy':
        if inventory['source_backed']:
            raise UpdateRefusal('Cannot update via copy bootstrap. Restore the original checkout and run the symlink update preview:\n  pa2s update --dry-run\nInspect the recorded source and selections with:\n  ' + maintenance_command('status'))
        groups(inventory)  # Detailed reason when ownership or selection is unknown.
        raise recovery_refusal('Cannot update via copy bootstrap: installation is not an established copy installation.', 'Restore the recorded installation or confirm the desired client and feature selections for an explicit bootstrap.')
    commands = [installer_command(source, clients, features) for clients, features in groups(inventory)]
    if 'maintenance' in inventory['features']:
        print('The retired Claude model router leaves maintenance only. To add documentation tools, preview:\n  '
              + explicit_bootstrap_command('--clients', 'claude', '--features', 'doc-harness', '--dry-run'))
    if not commands:
        raise UpdateRefusal('No installed selections to update. Preview an installation with the intended choices:\n  ' + explicit_bootstrap_command('--dry-run'))
    manifest = kit / 'installed.tsv'
    raw_manifest = manifest.read_bytes()
    rows = manifest_rows(manifest)
    entries = effective_entries(rows)
    receipt_digest = item_digest(receipt_path) if exists(receipt_path) else None
    target = {}
    retirement = set()
    for command in commands:
        install, retired = planned_paths(command, kit)
        target.update(install)
        retirement.update(retired)
    expected = set(target)
    if not expected:
        raise recovery_refusal('Target installer yielded no supported selections.', 'Select a release which supports the recorded installed clients and features with --ref, or explicitly confirm your intended selections.')
    known_extra = {kit / RECEIPT, Path.home() / '.local/bin/pa2s', kit / 'agy-AGENTS.block.sha256'}
    if retirement & expected:
        raise recovery_refusal('Target installer selected the same asset for install and retirement.', 'Use a target release with a consistent installation plan. Do not remove the conflicting asset while the target selects it.')
    for path in explicit_retire:
        if (not path.is_absolute() or path != Path(os.path.normpath(path)) or not path.is_relative_to(Path.home()) or path in expected | known_extra
                or path in retirement or path not in entries or entries[path][1] == 'retired'):
            raise recovery_refusal(f'Explicit retirement requires an omitted, currently recorded asset: {path}',
                                   'Remove the invalid retirement option; the preview below excludes it.',
                                   retire_assets=[value for value in explicit_retire if value != path])
        if any(other != path and other.is_relative_to(path) for other in expected | known_extra | set(entries)):
            raise recovery_refusal(f'Explicit retirement cannot contain another installed asset: {path}',
                                   'Remove this retirement option. The preview below excludes it.',
                                   retire_assets=[value for value in explicit_retire if value != path])
        if any(path.is_relative_to(other) for other in expected | known_extra):
            raise recovery_refusal(f'Explicit retirement cannot remove part of a selected install asset: {path}',
                                   'Remove this retirement option. The preview below excludes it.',
                                   retire_assets=[value for value in explicit_retire if value != path])
        retirement.add(path)
        commands[0].extend(('--retire-asset', str(path)))
    # All groups are checked against the current installation before any writes.
    def verify_occupied():
        for path in expected | known_extra | retirement:
            if exists(path) and (path not in entries or not unchanged(path, entries[path])):
                if path == Path.home() / '.local/bin/pa2s':
                    continue  # alias never displaces a foreign command
                if path == kit / RECEIPT and receipt_owned(kit):
                    continue
                raise asset_conflict(path)
    verify_occupied()
    omitted = sorted(path for path, entry in entries.items()
                     if entry[1] != 'retired' and path not in expected | known_extra | retirement)
    if omitted:
        paths = '\n'.join(f'  {path}' for path in omitted)
        instruction = retry_command(dry_run=True, retire_assets=(*explicit_retire, *omitted))
        raise UpdateRefusal(f'Installed assets omitted from the target:\n{paths}\n'
                            f'If these assets should be retired, run this preview:\n  {instruction}\n'
                            'Then repeat without --dry-run to confirm retirement. Unchanged assets are backed up; '
                            'modified or foreign assets must be preserved separately before retrying.')
    retired_before = {path: entries.get(path) for path in retirement if exists(path)}
    journal = kit / '.dashboard-update.json'
    server = dashboard_module(source, kit) if exists(kit / 'dashboard') or exists(journal) else None
    snapshot_error = None
    initial = []
    if server:
        try:
            initial = dashboard_snapshot(server, kit)
        except Refusal as error:
            snapshot_error = error
    pending = read_dashboard_recovery(journal, server) if server else []
    if initial or pending:
        print('Update will temporarily suspend and restore the verified dashboard; browser login will need renewal.', flush=True)
    # The caller's actual action, not an inherited environment value, decides
    # whether the children's dry-runs may report service preconditions.
    preflight_env = dict(os.environ)
    preflight_env.pop('PA2S_PREVIEW', None)
    preflight_env.pop('PA2S_MANAGED_DASHBOARD_PREFLIGHT', None)
    preflight_env.pop('PA2S_MANAGED_DASHBOARD_LAUNCHER', None)
    if server:
        preflight_env['PA2S_MANAGED_DASHBOARD_PREFLIGHT'] = '1'
    if dry_run:
        preflight_env['PA2S_PREVIEW'] = '1'
    for command in commands:
        run_installer(command, 'preflight', preflight_env, extra=['--dry-run'])
    if dry_run:
        return
    if snapshot_error:
        raise snapshot_error
    # Keep the existing budget writer lock across all selected groups. The
    # child installers verify the same inherited descriptor before writing.
    sys.path.insert(0, str(source / 'shared/scripts'))
    from budget_cron import budget_lock
    with budget_lock(kit) as fd:
        current_rows = manifest_rows(manifest)
        if (manifest.read_bytes() != raw_manifest or current_rows != rows or effective_entries(current_rows) != entries
                or (item_digest(receipt_path) if exists(receipt_path) else None) != receipt_digest
                or observe(Path.home(), kit) != inventory):
            raise recovery_refusal('Installation changed during update preflight; retry.', 'Finish the concurrent installation or settings change, then retry using the new installation state.')
        verify_occupied()
        environment = dict(os.environ)
        environment.pop('PA2S_PREVIEW', None)
        environment.pop('PA2S_MANAGED_DASHBOARD_PREFLIGHT', None)
        environment.pop('PA2S_MANAGED_DASHBOARD_LAUNCHER', None)
        if server:
            environment['PA2S_MANAGED_DASHBOARD_LAUNCHER'] = '1'
        pass_fds = ()
        if fd is not None:
            environment['PA2S_OWNED_UPDATE_FD'] = str(fd)
            pass_fds = (fd,)
        with managed_dashboard_update(server, kit, initial, journal, pending, fd, source / 'shared/scripts/dashboard.py') as reconcile_dashboard:
            for command in commands:
                run_installer(command, 'apply', environment, pass_fds=pass_fds)
                reconcile_dashboard()
            final = observe(Path.home(), kit)
            if groups(final) != groups(inventory):
                raise recovery_refusal('Update selection verification failed.', 'Compare current client and feature selections with the intended retained selections. Restore any missing recorded assets or confirm an explicit reinstall.')
            final_entries = effective_entries(manifest_rows(kit / 'installed.tsv'))
            for path in expected:
                if path not in final_entries or not unchanged(path, final_entries[path]) or not same_content(target[path], path):
                    raise recovery_refusal(f'Updated asset verification failed: {path}', 'Preserve any unexpected content separately. Restore the exact recorded asset or resolve the occupied path before retrying.')
            for path in retirement:
                entry = final_entries.get(path)
                if not entry or entry[1] != 'retired' or exists(path):
                    raise recovery_refusal(f'Asset retirement verification failed: {path}', 'Preserve the occupied path and any recorded backup. Resolve the retirement conflict before retrying.')
                if path in retired_before:
                    backup = Path(entry[4])
                    original = retired_before[path]
                    if (not entry[4] or not original or not unchanged(backup, original)):
                        raise recovery_refusal(f'Retired asset backup verification failed: {path}', 'Keep the recorded backup and original path unchanged until their recorded content can be restored.')
            release = os.environ.get('PA2S_INSTALL_RELEASE')
            if release and final['release'] != release:
                raise recovery_refusal('Installed release provenance is incomplete.', 'Keep the recorded selections and resolve any missing or changed installed assets before retrying.')



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('observe', 'publish', 'alias', 'digest', 'update', 'owns', 'retire-legacy'))
    parser.add_argument('--kit', type=Path, default=Path.home() / '.config/pa2s')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--start-line', type=int, default=0)
    parser.add_argument('--release', default='')
    parser.add_argument('--dashboard-clients', default='')
    parser.add_argument('--resolve-legacy-dashboard', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--expected', nargs='*', type=Path, default=[])
    parser.add_argument('--retire-assets', default='')
    parser.add_argument('--claude', action='store_true')
    parser.add_argument('--retiring', action='store_true')
    args = parser.parse_args()
    try:
        if args.action == 'observe':
            print(json.dumps(observe(Path.home(), args.kit), sort_keys=True))
        elif args.action == 'digest':
            print(item_digest(args.source))
        elif args.action == 'owns':
            entry = read_manifest(args.kit / 'installed.tsv').get(args.source)
            return 0 if entry and (unchanged(args.source, entry) or
                                   args.retiring and historical_orchestrator(args.source, entry)) else 1
        elif args.action == 'retire-legacy':
            retire_legacy(args.kit, set(args.expected), args.claude)
        elif args.action == 'alias':
            install_alias(Path.home(), args.kit)
        elif args.action == 'publish':
            publish(args.kit, args.source, args.start_line, args.release, args.dashboard_clients.split(',') if args.dashboard_clients else [], args.expected, args.resolve_legacy_dashboard)
        elif args.action == 'update':
            update(args.source, args.kit, args.dry_run, tuple(Path(path) for path in args.retire_assets.splitlines()))
    except subprocess.CalledProcessError as error:
        print(f'PA²S: a maintenance command failed (exit {error.returncode}). Review the message above and retry:\n  {retry_command()}', file=sys.stderr)
        return 1
    except UpdateRefusal as error:
        print(f'PA²S: {error}', file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f'PA²S: {error}', file=sys.stderr)
        if args.action == 'update':
            print(recovery_steps('Preserve the reported files and finish any conflicting operation. Restore valid recorded content or resolve the reported service and ownership issue before retrying.'), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
