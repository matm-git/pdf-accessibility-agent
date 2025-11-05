import os
import logging
import google.cloud.logging

from callback_logging import log_query_to_model, log_model_response
from dotenv import load_dotenv
from google.adk.tools import exit_loop


from google.genai.types import Blob, Part
#from google.genai.artifacts import InMemoryArtifactService
from google.adk.agents.callback_context import CallbackContext
##from google.adk.tools import CallbackContext

from google.adk.models import LlmResponse, LlmRequest
from google.adk import Agent
from google.adk.tools import FunctionTool, ToolContext
from google.adk.agents import SequentialAgent, LoopAgent, ParallelAgent
from google.adk.tools.tool_context import ToolContext
from google.adk.tools.langchain_tool import LangchainTool  # import
from google.genai import types
#import google.genai.types as types

from langchain_community.tools import WikipediaQueryRun
from langchain_community.utilities import WikipediaAPIWrapper


cloud_logging_client = google.cloud.logging.Client()
cloud_logging_client.setup_logging()

load_dotenv()

model_name = os.getenv("MODEL")
print(model_name)

# Callback functions
def save_document_reference(callback_context: CallbackContext, llm_request: LlmRequest) -> None:
    if not (callback_context.user_content and callback_context.user_content.parts):
        logging.warning("No user content or parts found in callback_context.")
        return

    part = callback_context.user_content.parts[0]

    # Check if the part contains file data
    if part.inline_data and part.inline_data.data:
        file_data = part.inline_data.data
        mime_type = part.inline_data.mime_type

        # Define where to save the file on the server
        save_dir = "pdfs"
        os.makedirs(save_dir, exist_ok=True)
        # Use invocation_id for a unique filename
        file_path = os.path.join(save_dir, f"{callback_context.invocation_id}.pdf")

        try:
            # Write the file bytes to the local path
            with open(file_path, "wb") as f:
                f.write(file_data)
            logging.warning(f"File saved successfully to {file_path} (MIME type: {mime_type})")
        except IOError as e:
            logging.error(f"Failed to write file to {file_path}: {e}")
    else:
        logging.warning("First part of user content did not contain inline file data.")




# Tools
def summarize_document_tool(tool_context: ToolContext) -> dict:
    artifact_name = tool_context.state.get("temp:doc_artifact_name")
    if not artifact_name:
        return {"error": "Document artifact name not found in state."}

    try:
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



def save_pdf(tool_context: ToolContext, file_bytes: bytes) -> dict[str, str]:
    """Saves an uploaded PDF file to the server in the 'pdfs/' directory.

    Args:
        tool_context (ToolContext): The tool context containing the uploaded file.
        file_bytes: The pdf file converted into bytes
    Returns:
        dict[str, str]: A dictionary with the status and path of the saved file.
    """

    
    '''
    uploaded_parts = tool_context.input_parts
    if not uploaded_parts:
        return {"status": "error", "message": "No file uploaded to save."}

    part = uploaded_parts[0]
    if not (part.inline_data and part.inline_data.data):
        return {"status": "error", "message": "Uploaded file part has no content."}

    # The file data is in bytes
    file_data = part.inline_data.data
    '''
    # Create the path and save the file

    pdf_artifact = types.Part.from_data(
        data=file_bytes,
        mime_type="application/pdf"
    )


    save_dir = "pdfs"
    os.makedirs(save_dir, exist_ok=True)
    file_path = os.path.join(save_dir, f"{tool_context.invocation_id}.pdf")
    tool_context.save_artifact(file_path, pdf_artifact)

    ##with open(file_path, "wb") as f:
    ##    f.write(file_data)


    logging.info(f"PDF file saved to {file_path}")
    return {"status": "success", "file_path": file_path}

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
    - Then DO NOT use the 'write_file' tool to save the file. 
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=1,
    ),
    tools=[
        #LangchainTool(tool=WikipediaQueryRun(api_wrapper=WikipediaAPIWrapper())),
        read_file,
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
    name="pdf_accessibility_agent",
    model=model_name,
    description="Validates and modifies an uploaded PDF to comply with WCAG 2.1 and PDF/UA standards, then saves it.",
    instruction="""
    INSTRUCTIONS:
    run save_document_reference context and pass it CallbackContext
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=0.7,
    ),
    ##tools=[save_document_reference],
    before_model_callback=save_document_reference,
)


'''
root_agent = Agent(
    name="pdf_accessibility_agent",
    model=model_name,
    description="Validates and modifies an uploaded PDF to comply with WCAG 2.1 and PDF/UA standards, then saves it.",
    instruction="""
    INSTRUCTIONS:
    0. First run check_available_docs tool and pass it ToolContext
    1.  Validate that the file uploaded by the user is a PDF. If it is not a PDF, respond with an error message.
    2.  If it is a PDF, analyze it for compliance with WCAG 2.1 and PDF/UA standards.
    3.  Make the necessary changes to the PDF to ensure it is compliant. This includes, but is not limited to, adding tags, alt text for images, and ensuring a logical reading order.
    4.  After modifying the PDF, use the 'save_pdf' tool to save the compliant version to the server.
    5.  Confirm to the user that the file has been processed and saved.
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=0.7,
    ),
    tools=[check_available_docs, save_pdf],
)
'''