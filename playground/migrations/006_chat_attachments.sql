-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Chat attachments: the file content (up to 1 MB each) moves out of chat_messages.attachments
-- into its own table. Every chat view reads chat_messages but only needs name, size and safety;
-- only the model's history (ChatService._history) reads the content. ord = the file's index in
-- the message's attachments list.

CREATE TABLE chat_attachments (
  message_id  TEXT NOT NULL REFERENCES chat_messages (id) ON DELETE CASCADE,
  ord         INTEGER NOT NULL,
  content     TEXT NOT NULL,
  PRIMARY KEY (message_id, ord)
);

INSERT INTO chat_attachments (message_id, ord, content)
  SELECT m.id, a.key, COALESCE(json_extract(a.value, '$.content'), '')
  FROM chat_messages m, json_each(m.attachments) a
  WHERE m.attachments != '[]';

UPDATE chat_messages
  SET attachments = (
    SELECT json_group_array(json_remove(a.value, '$.content'))
    FROM json_each(chat_messages.attachments) a
  )
  WHERE attachments != '[]';
