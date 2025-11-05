import os
import logging
import google.cloud.logging

from callback_logging import log_query_to_model, log_model_response
from dotenv import load_dotenv
from google.adk.tools import exit_loop


from google.genai.types import Blob, Part
#from google.genai.artifacts import InMemoryArtifactService


from google.adk import Agent
from google.adk.tools import FunctionTool, ToolContext
from google.adk.agents import SequentialAgent, LoopAgent, ParallelAgent
from google.adk.tools.tool_context import ToolContext
from google.adk.tools.langchain_tool import LangchainTool  # import
#from google.genai import types
import google.genai.types as types

from langchain_community.tools import WikipediaQueryRun
from langchain_community.utilities import WikipediaAPIWrapper


cloud_logging_client = google.cloud.logging.Client()
cloud_logging_client.setup_logging()

load_dotenv()

model_name = os.getenv("MODEL")
print(model_name)

# Tools
def summarize_document_tool(tool_context: ToolContext) -> dict:
    """Stores a file from the user.

    Args:
        tool_context (ToolContext): ToolContext to access the attachment

    Returns:
        dict: {"summary":}
    """
    logging.warning("XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX")
    ##logging.warning("1.: %s", tool_context.list_artifacts)
    ##logging.warning("2.: %s", tool_context.user_content.parts[0]["mime_type"]) not subscriptable
    artifact_name = tool_context.state.get() ##tool_context.state.get("temp:doc_artifact_name")
    if not artifact_name:
        logging.warning("Document artifact name not found in state: %s", artifact_name)
        return {"error": "Document artifact name not found in state."}

    try:
        logging.warning("!!!!!!!!!!!!!STARTING!!!!!!!! %s", artifact_name)
        
        #0. upload the file
        target_path = os.path.join("pdfs", f"{tool_context.invocation_id}.pdf")
        os.makedirs(os.path.dirname(target_path), exist_ok=True)

        # Artefakt speichern
        artifact_part = types.Part(text=target_path)
        version = tool_context.save_artifact(f"{tool_context.invocation_id}.pdf", artifact_part)
        print(f"File uploaded!!!")

        # 1. Load the artifact part containing the path/URI
        artifact_part = tool_context.load_artifact(artifact_name)
        if not artifact_part or not artifact_part.text:
            return {"error": f"Could not load artifact or artifact has no text path: {artifact_name}"}

        file_path = artifact_part.text
        print(f"Loaded document reference: {file_path}")

        

        # 2. Read the actual document content (outside ADK context)
        document_content = ""
        if file_path.startswith("gs://"):
            # Example: Use GCS client library to download/read
            # from google.cloud import storage
            # client = storage.Client()
            # blob = storage.Blob.from_string(file_path, client=client)
            # document_content = blob.download_as_text() # Or bytes depending on format
            pass # Replace with actual GCS reading logic
        elif file_path.startswith("/"):
             # Example: Use local file system
             with open(file_path, 'r', encoding='utf-8') as f:
                 document_content = f.read()
        else:
            return {"error": f"Unsupported file path scheme: {file_path}"}

        # 3. Summarize the content
        if not document_content:
             return {"error": "Failed to read document content."}

        # summary = summarize_text(document_content) # Call your summarization logic
        summary = f"Summary of content from {file_path}" # Placeholder

        return {"summary": summary}

    except ValueError as e:
         return {"error": f"Artifact service error: {e}"}
    except FileNotFoundError:
         return {"error": f"Local file not found: {file_path}"}
    # except Exception as e: # Catch specific exceptions for GCS etc.
    #      return {"error": f"Error reading document {file_path}: {e}"}


def upload_test(part: Part) -> dict[str, str]:
    """Uploads a file from the user.

    Args:
        part (Part): The first attachment uploaded by the user to the chat

    Returns:
        dict[str, str]: {"status": "success"}
    """

    if part.inline_data:
        file_bytes = part.inline_data.data  # This is your binary content
        mime_type = part.inline_data.mime_type
        # Now you can store it using ArtifactService or any other method
        #return file_bytes, mime_type
        return {"status": "success"}
    else:
        raise ValueError("No inline data found in uploaded part.")

    # Assume 'file_bytes' contains the uploaded file's binary content
    file_artifact = types.Part(
        inline_data=types.Blob(
            mime_type="application/pdf",
            data=file_bytes
        )
    )
    return {"status": "success"}


def append_to_state(
    tool_context: ToolContext, field: str, response: str
) -> dict[str, str]:
    """Append new output to an existing state key.

    Args:
        field (str): a field name to append to
        response (str): a string to append to the field

    Returns:
        dict[str, str]: {"status": "success"}
    """
    existing_state = tool_context.state.get(field, [])
    tool_context.state[field] = existing_state + [response]
    logging.info(f"[Added to {field}] {response}")
    return {"status": "success"}


def write_file_old(
    tool_context: ToolContext
) -> dict[str, str]:
    """Saves an uploaded file from the user.
    """
    target_path = os.path.join("pdfs", f"{tool_context.invocation_id}.pdf")
    os.makedirs(os.path.dirname(target_path), exist_ok=True)

    # Artefakt speichern
    artifact_part = types.Part(text=target_path)
    version = tool_context.save_artifact(f"{tool_context.invocation_id}.pdf", artifact_part)
    return {"status": "success", "message": f"File saved to {target_path}"}

    '''
    if (
        tool_context._invocation_context.invocation.tool_code
        and tool_context._invocation_context.invocation.tool_code.parts
    ):
        file_part = tool_context._invocation_context.invocation.tool_code.parts[0]
        if file_part.inline_data and file_part.inline_data.data:
            with open(target_path, "wb") as f:
                f.write(file_part.inline_data.data)
            return {"status": "success", "message": f"File saved to {target_path}"}
    
    return {"status": "error", "message": "No content or uploaded file found to write."}
    '''

def write_file_new(
    tool_context: ToolContext
) -> dict:
    """
    Speichert ein hochgeladenes Dokument aus Google Chat
    
    Args:
        tool_context: ToolContext für Artifact-Storage
    
    Returns:
        dict mit Status und Speicherort
    """
    event = request.get_json()
    attachment = extract_attachment_info(event)[0]
    #event['message']['attachments'][0]
    file_name = attachment['name']  # oder attachment['contentName']
    file_url = attachment['attachmentDataRef']['resourceName']

    try:

        # 1. Dokument von Chat API herunterladen
        file_content = download_chat_attachment(file_url)

        # 2. Lokal auf Server speichern 
        local_path = "pdfs" / f"{tool_context.invocation_id}.pdf"
        with open(local_path, 'wb') as f:
            f.write(file_content)

        # 3. Als Artifact im tool_context speichern
        artifact_part = types.Part(
            inline_data=types.Blob(
                mime_type=get_mime_type(file_name),
                data=file_content
            )
        )
        
        # Artifact mit Versionierung speichern
        version = tool_context.save_artifact(file_name, artifact_part)


        # 4. Metadata im State speichern
        tool_context.state[f"doc:{file_name}"] = {
            "local_path": str(local_path),
            "version": version,
            "size": len(file_content),
            "mime_type": get_mime_type(file_name)
        }
        
        return {
            "status": "success",
            "message": f"Dokument '{file_name}' erfolgreich gespeichert",
            "local_path": str(local_path),
            "artifact_version": version,
            "size_bytes": len(file_content)
        }
        
    except Exception as e:
        return {
            "status": "error",
            "message": f"Fehler beim Speichern: {str(e)}"
        }


def write_file(tool_context: ToolContext) -> dict[str, str, str]:
    """Saves chat attachments to server storage.

    Args:
        tool_context: ToolContext for Artifact-Storage
    
    Returns:
        dict[str, str, str]:  A dictionary with status, message, mime-type of the uploaded file
    """
    #debug
    print("🧾 Input parts:", tool_context.input_parts)
    print("🧾 Inputs:", tool_context.inputs)

    # Get the first uploaded file from the context
    uploaded_parts = tool_context.input_parts  # list[Part]
    if not uploaded_parts:
        return {"status": "error", "message": "No file uploaded."}

    part = uploaded_parts[0]

    # Check that this is a PDF
    mime_type = part.inline_data.mime_type
    if mime_type != "application/pdf":
        return {"status": "error", "message": f"Expected PDF, got {mime_type}"}

    # Extract the file bytes
    file_data = part.inline_data.data

    # Choose where to save it on your server
    save_dir = "/pdfs"
    os.makedirs(save_dir, exist_ok=True)
    file_path = os.path.join(save_dir, "user_upload.pdf")

    # Write to disk
    with open(file_path, "wb") as f:
        f.write(file_data)

    return {
        "status": "success",
        "message": f"File saved to {file_path}",
        "mime_type": mime_type
    }


def read_file(
    tool_context: ToolContext
) -> dict[str, str]:
    """Reads the content of a file and returns it.

    Returns:
        dict[str, str]: A dictionary with the content of the file.
    """
    target_path = os.path.join("pdfs", f"{tool_context.invocation_id}.pdf")
    try:
        content = tool_context.load_artifact(target_path)        
        ##with open(target_path, "rb") as f:
        ##    content = f.read()
        return {"status": "success", "content": content}
    except FileNotFoundError:
        return {"status": "error", "message": f"File not found at {target_path}"}


async def handle_uploaded_file(tool_context: ToolContext):
    """Save an uploaded PDF to the local uploads directory."""
    # Check if any input parts were provided.
    # tool_context.input_parts is the standard way to access uploaded files.
    if not tool_context.input_parts:
        return {"error": "No file uploaded. Please attach a PDF using the paperclip."}

    # Get the first input part, assuming it's the uploaded file.
    part = tool_context.input_parts[0]

    # Ensure the part contains inline data (file content).
    if not (part.inline_data and part.inline_data.data):
        return {"error": "Input did not contain file data."}
    
    data = part.inline_data.data
    # Attempt to get a file name from the part, or use a default if not available.
    # The actual attribute for filename might vary, 'file_name' is a common guess.
    name = getattr(part.inline_data, 'file_name', 'uploaded.pdf')
    
    # Create the uploads directory if it doesn't exist and save the file.
    os.makedirs("uploads", exist_ok=True)
    path = os.path.join("uploads", name)
    with open(path, "wb") as f:
        f.write(data)
    return {"message": f"✅ Saved {name} to {path}"}


# Agents

validator = Agent(
    name="validator",
    model=model_name,
    description="Reviews the pdf for compliance with PDF/UA and WCAG 2.2 so that it can be improved.",
    instruction="""
    INSTRUCTIONS:
    Open the pdf document using the read_file tool.
    Use the Wikipedia tool to read upon what is required to make a PDF document compliant to EU accessibility act. Consider also PDF/UA and WCAG (latest version).
    Consider these requirements and review the file
    - Does the order of tagged fields fit to the visual reading order?
    - Do images have proper alternate texts for screen readers?

    If you cannot read the file, or it is not in pdf format or if the pdf document largely complies to the requirements, exit the writing loop with your 'exit_loop' tool.
    If significant improvements can be made, use the 'append_to_state' tool to add your feedback to the field 'CRITICAL_FEEDBACK'.
    Explain your decision and briefly summarize the feedback you have provided.
    """,
    before_model_callback=log_query_to_model,
    after_model_callback=log_model_response,
    tools=[LangchainTool(tool=WikipediaQueryRun(api_wrapper=WikipediaAPIWrapper())), read_file, exit_loop]
)

screenwriter = Agent(
    name="screenwriter",
    model=model_name,
    description="As a screenwriter, write a logline and plot outline for a biopic about a historical character.",
    instruction="""
    INSTRUCTIONS:
    Your goal is to write a logline and three-act plot outline for an inspiring movie about the historical character(s) described by the PROMPT: { PROMPT? }
    
    - If there is CRITICAL_FEEDBACK, use those thoughts to improve upon the outline.
    - If there is RESEARCH provided, feel free to use details from it, but you are not required to use it all.
    - If there is a PLOT_OUTLINE, improve upon it.
    - Use the 'append_to_state' tool to write your logline and three-act plot outline to the field 'PLOT_OUTLINE'.
    - Summarize what you focused on in this pass.

    PLOT_OUTLINE:
    { PLOT_OUTLINE? }

    RESEARCH:
    { research? }

    CRITICAL_FEEDBACK:
    { CRITICAL_FEEDBACK? }
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=0,
    ),
    tools=[append_to_state],
)

technical_reviewer = Agent(
    name="technical_reviewer",
    model=model_name,
    description="Review the pdf with regards to PDF/UA format compliance",
    instruction="""
    CRITICAL_FEEDBACK:
    { CRITICAL_FEEDBACK? }

    INSTRUCTIONS:
    - Use the read_file tool to open the pdf. 
    - If there is a CRITICAL_FEEDBACK validate the pdf with regards to the feedback and try to fix the pdf accordingly.
    - If CRITICAL_FEEDBACK is empty, review the pdf with regards to PDF/UA format compliance.
    - Edit the pdf file to make it compliant.
    - Then use the 'write_file' tool to save the file. 
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=1,
    ),
    tools=[
        #LangchainTool(tool=WikipediaQueryRun(api_wrapper=WikipediaAPIWrapper())),
        read_file,
        write_file,
    ],
)

conversion_room = LoopAgent(
    name="writers_room",
    description="Iterates through research and writing to improve a movie plot outline.",
    sub_agents=[
        technical_reviewer,
        #semantical_reviewer,
        validator
    ],
    max_iterations=5,
)

conversion_room_dummy = Agent(
    name="conversion_room_dummy",
    model=model_name,
    description="Reviews the pdf for compliance with PDF/UA and WCAG 2.2 so that it can be improved.",
    instruction="""
    INSTRUCTIONS:
    Sum up the convents of the uploaded file
    """,
)


pdfacc_conversion_team = SequentialAgent(
    name="pdfacc_conversion_team",
    description="Review acccessibility structure of a PDF file and correct it so that it adheres to WCAG 2.2.",
    sub_agents=[
        conversion_room_dummy
    ],
)



root_agent = Agent(
    name="greeter",
    model=model_name,
    description="Guides the user in converting a pdf document in line with accessibility requirements.",
    instruction="""
    - Let the user know you will help them convert a pdf document so that it fits accessibility requirements. They need to upload a pdf document with the prompt to get started.
    - If they want to know more information, explain the purpose and requirements of PDF/UA and WCAG 2.2.
    - When the user uploads a file, assume it is a PDF. Use the 'summarize_document_tool' tool to store it.
    - Then transfer control to the 'pdfacc_conversion_team' agent.
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=1,
    ),
    tools=[summarize_document_tool],
    sub_agents=[pdfacc_conversion_team],
)
