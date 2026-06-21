import re

from loguru import logger


def sanitize_index_name(name: str, db_type: str = "weaviate") -> str:
    """
    Sanitize index/collection name to meet database requirements.
    
    Args:
        name: The original index/collection name
        db_type: The type of vector database ("weaviate" or "pinecone")
        
    Returns:
        A sanitized index/collection name that meets database requirements
    """
    if db_type.lower() == "opensearch":
        index_name = name.lower()
        index_name = index_name.replace(" ", "_")

        index_name = re.sub(r'[^a-z0-9-]', '-', index_name)

        if index_name and not index_name[0].isalpha():
            index_name = 'p' + index_name

        if index_name and not (index_name[-1].isalnum()):
            index_name = index_name + '0'

        if len(index_name) > 45:
            index_name = index_name[:45]

        return index_name

    elif db_type.lower() == "weaviate":
        # Weaviate requires class names to:
        # - Start with an uppercase letter
        # - Contain only alphanumeric characters (no hyphens or special characters)
        
        # Remove any non-alphanumeric characters (except underscores)
        sanitized = re.sub(r'[^a-zA-Z0-9_]', '', name)
        
        # Convert to CamelCase if there are hyphens or underscores
        if '-' in name or '_' in name:
            parts = re.split(r'[-_]', name)
            sanitized = ''.join(part.capitalize() for part in parts)
        else:
            # Just capitalize the first letter
            sanitized = name[0].upper() + name[1:] if name else name
        
        # Ensure it starts with a letter
        if sanitized and not sanitized[0].isalpha():
            sanitized = 'C' + sanitized
            
    elif db_type.lower() == "pinecone":
        # Pinecone index names must:
        # - Be between 1-45 characters
        # - Only contain lowercase letters, numbers, and hyphens
        # - Start with a letter
        # - End with a letter or number
        
        # Convert to lowercase
        sanitized = name.lower()
        
        # Replace any character that's not a lowercase letter, number, or hyphen with a hyphen
        sanitized = re.sub(r'[^a-z0-9-]', '-', sanitized)
        
        # Ensure it starts with a letter
        if sanitized and not sanitized[0].isalpha():
            sanitized = 'p' + sanitized
            
        # Ensure it ends with a letter or number
        if sanitized and not (sanitized[-1].isalnum()):
            sanitized = sanitized + '0'

        if len(sanitized) > 45:
            sanitized = sanitized[:45]
    else:
        # For unknown database types, just return the original name
        logger.warning(f"Unknown database type: {db_type}. Returning original name.")
        return name
    
    if sanitized != name:
        logger.debug(f"Sanitized {db_type} index name from '{name}' to '{sanitized}'")
        
    return sanitized


def sanitize_namespace(namespace: str, db_type: str = "weaviate") -> str:
    """
    Sanitize namespace/tenant name to meet database requirements.
    
    Args:
        namespace: The original namespace/tenant name
        db_type: The type of vector database ("weaviate" or "pinecone")
        
    Returns:
        A sanitized namespace/tenant name that meets database requirements
    """
    # add 'opensearch' to known types handled like 'elasticsearch'
    if db_type in ("elasticsearch", "opensearch"):
        ns = namespace.lower()
        ns = ns.replace(" ", "_")
        # ...other existing elasticsearch namespace sanitization rules...
        return ns

    if db_type.lower() == "weaviate":
        # Weaviate tenant names have fewer restrictions than collection names
        # But we'll still sanitize to ensure consistency
        
        # Remove any non-alphanumeric characters (except underscores and hyphens)
        sanitized = re.sub(r'[^a-zA-Z0-9_-]', '', namespace)

    else:
        # For unknown database types, just return the original namespace
        logger.warning(f"Unknown database type: {db_type}. Returning original namespace.")
        return namespace
    
    if sanitized != namespace:
        logger.debug(f"Sanitized {db_type} namespace from '{namespace}' to '{sanitized}'")
        
    return sanitized