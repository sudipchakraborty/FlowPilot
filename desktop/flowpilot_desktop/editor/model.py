"""@file Hierarchy queries and work type labels for native item editing."""

from ..selectors import parent_path

KIND_LABELS = {'project': 'Project', 'epic': 'Epic', 'task': 'Task', 'subtask': 'Subtask'}
PRIORITY_LABELS = {'low': 'Low', 'medium': 'Medium', 'high': 'High', 'urgent': 'Urgent'}
CHILD_KINDS = {'project': 'epic', 'epic': 'task', 'task': 'subtask', 'subtask': 'subtask'}


def item_path(items, item_id):
    """@return A label from the highest ancestor to the supplied item."""
    by_id = items if isinstance(items, dict) else {item['id']: item for item in items}
    item = by_id[item_id]
    return ' / '.join(filter(None, (parent_path(item, by_id), item['title'])))


def next_sibling_id(items, item):
    """@return The insertion anchor for the item's current position, if any."""
    siblings = (sibling['id'] for sibling in items if sibling['parentId'] == item['parentId'])
    for sibling_id in siblings:
        if sibling_id == item['id']:
            return next(siblings, None)
    return None
