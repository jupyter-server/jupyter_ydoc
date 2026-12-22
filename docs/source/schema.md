# Schemas

Yjs is untyped. We must know what each attribute contains at build-time and cast its values when accessing them. It is essential to ensure both models use the same schema, to prevent errors at run-time because of a wrong cast. For this purpose, in the following sections, we can find the description of the schema used by each model in case we want to extend them to create a custom model.

## YFile

```typescript
{
	/**
	 * Contains the state of the document.
	 * At the moment the only mandatory attributes are path and dirty.
	*/
	"state": YMap<string, any>,
	/**
	 * Contains the content of the document.
	*/
	"source": YText

}
```

### state:
```typescript
{
	/**
	 * Whether the document is dirty.
	*/
	"dirty": bool,
	/**
	 * Document's path.
	*/
	"path": str
}
```

## YNotebook

```typescript
{
	/**
	 * Contains the state of the document.
	 * At the moment the only mandatory attributes are path and dirty.
	*/
	"state": YMap<string, any>,
	/**
	 * Contains document's metadata.
	 *
	 * Note: Do not confuse it with the notebook's metadata attribute,
	 * "meta" has `nbformat`, `nbformat_minor`, and `metadata`
	*/
	"meta": YMap<string, any>,
	/**
	 * The list of YMap that stores the data of each cell.
	*/
	"cells": YArray<YMap<string, any>>
}
```

### state:
```typescript
{
	/**
	 * Whether the document is dirty.
	*/
	"dirty": bool,
	/**
	 * Document's path.
	*/
	"path": str
}
```

### meta:
```typescript
{
	/**
	 * The version of the notebook format supported by the schema.
	*/
	"nbformat": number,
	/**
	 * The minor version of the notebook format.
	*/
	"nbformat_minor": number,
	/**
	 * Notebook's metadata.
	*/
	"metadata": YMap<string, any>
}
```

### cells
```typescript
[
	/**
	 * The following JSON object is actually a YMap that contains
	 * the described attributes.
	*/
	{
		/**
		 * Cell's id.
		*/
		"id": str,
		/**
		 * Cell type.
		*/
		"cell_type": str,
		/**
		 * The content of the cell (the code).
		*/
		"source": YText,
		/**
		 * Cell's metadata.
		*/
		"metadata": YMap<string, any>,
		/**
		 * The execution count.
		*/
		"execution_count": Int | None,
		/**
		 * Cell's outputs.
		*/
		"outputs": [] | None,
		/**
		 * Cell's attachments.
		*/
		"attachments": {} | None
	}
]
```

### outputs

The outputs of a code cell are nbformat outputs stored as `YMap`, with the `text` of a stream output as a `YText`. While the kernel waits for input, the outputs can also hold a pending input request, which `YNotebook.get()` and `YCodeCell.toJSON()` leave out:

```typescript
{
	"output_type": "stdin",
	/**
	 * The `msg_id` of the kernel's `input_request`.
	*/
	"msg_id": str,
	"prompt": str,
	"password": bool
}
```

An input request goes through three steps:

1. When the kernel sends an `input_request`, the server adds the entry with `add_stdin_output()`. Only the server writes it.
2. A client sends the reply to the server in a request.
3. The server sends the `input_reply` to the kernel and replaces the entry with a `stdin` stream output, with `replace_stdin_output()`.

The entry never holds the reply, and the `stdin` stream shows eight dots in place of a password, so a password does not reach the other clients or the document history.

When a kernel stops waiting for input, and when the server loads a document, the server removes the requests that no kernel waits for, with `remove_stdin_outputs()`. With jupyter-collaboration, the server can call it when the room emits its `initialize` event, which comes after the room has loaded the document.
