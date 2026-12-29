-- A missing row uses the display default. Store an explicit choice even
-- when it selects today's default. Keep unknown IDs across app versions.
CREATE TABLE object_images (
    garden_id TEXT UNIQUE REFERENCES gardens(garden_id) ON DELETE CASCADE,
    system_id TEXT UNIQUE REFERENCES systems(system_id) ON DELETE CASCADE,
    image_id  TEXT NOT NULL CHECK (length(image_id) > 0),
    CHECK ((garden_id IS NULL) != (system_id IS NULL))
) STRICT;
