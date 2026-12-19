"""Field capabilities exposed by the explicit maintenance source picker."""
from core.custom_source.views import custom_source_views
from core.i18n import get_config_locale, t
from core.metatube.state import metatube_state
from core.source_config import get_manual_only_sources
from core.scraper import source_display_name

ELEMENTS = ('cover', 'plot', 'samples', 'tags')
# Fields returned by each built-in's detail parser. A supported field can
# still be absent on a particular release.
_BUILTIN = {
    'dmm': ELEMENTS, 'jav321': ELEMENTS, 'd2pass': ELEMENTS, 'heyzo': ELEMENTS,
    'fc-javten': ELEMENTS, 'jable': ('cover', 'plot', 'tags'),
    'javbus': ('cover', 'samples', 'tags'), 'javdb': ('cover', 'samples', 'tags'),
    'fc2': ('cover', 'samples', 'tags'), 'javlibrary': ('cover', 'samples', 'tags'),
    'avsox': ('cover', 'tags'),
}
_CUSTOM_FIELDS = {'cover': 'cover', 'summary': 'plot', 'sample_images': 'samples', 'tags': 'tags'}


def element_sources(config, shell):
    options = {field: [] for field in ELEMENTS}
    manual = get_manual_only_sources()
    manual_ids = {source.id for source in manual}
    providers = {p['id']: p for p in metatube_state.provider_statuses()}
    locale = get_config_locale(config)
    rows = [row for row in config.get('sources') or [] if isinstance(row, dict)]
    seen = set()

    def add(source, label, fields):
        if source in seen:
            return
        seen.add(source)
        for field in fields:
            options[field].append({'id': source, 'label': label or source})

    for row in sorted(rows, key=lambda row: row.get('order') if isinstance(row.get('order'), int) else 0):
        source = row.get('id')
        if (not isinstance(source, str) or row.get('enabled') is not True
                or row.get('manual_only') or source in manual_ids):
            continue
        if source in _BUILTIN:
            add(source, row.get('display_name_raw') or source_display_name(source), _BUILTIN[source])
        elif source.startswith('metatube:') and source.removeprefix('metatube:').strip():
            status = providers.get(source)
            if not status or not (status['available'] or status['retryable']):
                continue
            label = row.get('display_name_raw') or source_display_name(source)
            if status['retryable']:
                label = t('settings.sources.mt_retry_label', locale, name=label)
            elif status['checked_at'] is None:
                label = t('settings.sources.mt_untested_label', locale, name=label)
            add(source, label, ELEMENTS)
    if shell.get('available'):
        sites = shell.get('sites')
        for source in manual:
            if sites is None or source.id in sites:
                add(source.id, source.display_name_key, _BUILTIN[source.id])
    # Use the same snapshot for built-in and custom sources, even before first-run setup.
    for view in custom_source_views(config):
        if view.routable:
            spec = view.loaded.spec
            if spec.fetch == 'cf' and not shell.get('available'):
                continue
            add(view.config.id, spec.name, [_CUSTOM_FIELDS[f.name] for f in spec.fields if f.name in _CUSTOM_FIELDS])
    return options
