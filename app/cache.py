import os
import re
import subprocess


class Cache:
    # Tags that cache types put on their entries, where they differ from the type code
    tags = {
        'layout': 'LAYOUT_GENERAL_CACHE_TAG',
    }

    def __init__(self, app):
        self.app = app

    def bin_magento(self):
        return self.app.settings.get('bin_magento_command')

    def run(self, command):
        try:
            return self.app.terminal.run(command)
        except subprocess.CalledProcessError as err:
            print(err.output.decode().strip('\n\r'))
            print('[MagentoWorkflow] bin/magento is broken, trying to remove cache manually')
            return self.app.terminal.run('rm -rf var/cache var/page_cache')

    def flush(self):
        result = self.run(self.bin_magento() + ' cache:flush')
        self.run('rm -rf var/cache var/page_cache')
        return result

    def clean(self, type=None):
        if type is None:
            type = self.get_types_to_clean()
            entries = self.get_entries_to_remove()
            if entries and self.is_file_backend():
                self.remove_entries(entries)
            elif entries:
                type.add('config')
            if len(type) == 0:
                return

        cmd = '{} cache:clean '.format(self.bin_magento())
        if isinstance(type, (set, list)):
            cmd += ' '.join(type)
        elif type != 'All':
            cmd += type

        result = self.run(cmd)
        self.run('rm -rf var/page_cache')
        self.remove_leftovers(type)
        return result

    def remove_leftovers(self, type):
        # Magento 2.4.9 loses entries from its tag index (var/cache/symfony/tags)
        # on parallel requests and cache:clean skips them. The tags are also
        # written in the entries: s:6:"CONFIG";
        if type == 'All':
            return self.run('rm -rf var/cache')

        types = type if isinstance(type, (set, list)) else [type]
        # full_page is stored in var/page_cache
        tags = [self.tags.get(t, t.upper()) for t in sorted(types) if t != 'full_page']

        if tags:
            self.remove_files('s:[0-9]+:.({}).;'.format('|'.join(tags)))

    def remove_files(self, regex):
        # No quotes in the regex. sh -c keeps the pipe inside of the docker container
        return self.run("sh -c 'grep -rlaE \"{}\" var/cache | xargs rm -f'".format(regex))

    def get_types_to_clean(self):
        rules = {
            r'^(?!.*/ui_component/).*/etc/.*\.(xml|xsd)': ['config', 'compiled_config'],
            r'/Block/.*\.php': ['block_html'],
            r'/Controller/.*\.php': ['full_page'],
            r'/Plugin/.*\.php': ['block_html'],
            r'/.*Layout.*\.php': ['layout'],
            r'/templates/.*\.phtml': ['block_html'],
            r'/layout/.*\.xml': ['layout', 'block_html'],
            r'/page_layout/.*\.xml': ['layout', 'block_html'],
            r'/i18n/.*\.csv': ['translate', 'block_html'],
            r'/menu\.xml': ['block_html'],
            r'\.(php|xml|json)': ['full_page'],
            r'/web/css/': ['full_page'],
            r'/web/js/': ['full_page', 'block_html'],
            r'/requirejs-config\.js': ['full_page'],
            r'/.*\.html': ['full_page'],
        }

        types = set()
        for pattern in rules:
            if re.findall(pattern, self.app.filepath):
                for cache_type in rules[pattern]:
                    types.add(cache_type)

        if len(types) > 0:
            types.add('full_page')

        return types

    def get_entries_to_remove(self):
        # Cleaning the whole 'config' type also drops DI config, which takes
        # 15+ seconds to rebuild. Remove only the entries the file affects.
        rules = {
            # Page Builder stage caches form defaults per type: CONTENT_TYPE_<name>
            r'/ui_component/.*\.xml': ['UI_COMPONENT_CONFIGURATION_*', 'CONTENT_TYPE_*'],
            r'/pagebuilder/.*\.xml': ['PAGEBUILDER_CONFIG', 'CONTENT_TYPE_*'],
        }

        entries = []
        for pattern in rules:
            if re.findall(pattern, self.app.filepath):
                entries.extend(e for e in rules[pattern] if e not in entries)

        return entries

    def is_file_backend(self):
        env = os.path.join(self.app.workdir, 'app', 'etc', 'env.php')
        try:
            with open(env) as f:
                # Custom cache backends are set as a class name: 'backend' => '...Redis'
                return not re.search(r"'backend'\s*=>\s*'", f.read())
        except OSError:
            return False

    def remove_entries(self, entries):
        # Up to Magento 2.4.8 the entry id is in the file name
        paths = ' '.join('var/cache/mage--*/mage---*_' + e for e in entries)
        self.run("sh -c 'rm -f {}'".format(paths))

        # Since 2.4.9 the names are hashes, the id is a line of its own in the file
        ids = '|'.join(e.replace('*', '.*') for e in entries)
        return self.remove_files('^({})$'.format(ids))

    def type(self):
        return [
            ['Block HTML Output', 'block_html'],
            ['Configuration', 'config'],
            ['Database DDL operations', 'db_ddl'],
            ['FPC', 'full_page'],
            ['Layouts', 'layout'],
            ['Translations', 'translate'],
        ]
