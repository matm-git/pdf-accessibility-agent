import os
import logging
import google.cloud.logging
from callback_logging import log_query_to_model, log_model_response
from dotenv import load_dotenv

from google.genai import types

##from google.adk.tools.crewai_tool import CrewaiTool
##from crewai import BaseTool
##from crewai import Agent as CrewAIAgent, Task, Crew

from pypdf import PdfReader, PdfWriter

from google.adk.tools import exit_loop
from google.genai.types import Blob, Part
from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmResponse, LlmRequest
from google.adk.tools import FunctionTool, ToolContext
from google.adk.agents import Agent
from google.adk.agents import SequentialAgent, LoopAgent, ParallelAgent
from google.adk.tools.tool_context import ToolContext
from google.adk.tools.langchain_tool import LangchainTool  # import

cloud_logging_client = google.cloud.logging.Client()
cloud_logging_client.setup_logging()

load_dotenv()

model_name = os.getenv("MODEL")
print(model_name)



# Callback functions
def save_document(callback_context: CallbackContext, llm_response: LlmResponse) -> None:
    """Saves document content to a file in the 'pdfs/' directory.

    It first checks if 'modified_file_content' is present in the llm_response state
    and saves that. If not, it falls back to saving the original uploaded document
    from the user's request.

    Args:
        callback_context (CallbackContext): The callback_context containing the uploaded file.
        llm_response (LlmResponse): The response from the LLM, which might contain state.
    """
    file_data = None
    source = ""

    # Prioritize modified content from state
    if callback_context.state and "modified_file_content" in callback_context.state:
        file_data = callback_context.state["modified_file_content"]
        source = "modified state"
    # Fallback to original user upload
    elif callback_context.user_content and callback_context.user_content.parts:
        part = callback_context.user_content.parts[0]
        if part.inline_data and part.inline_data.data:
            file_data = part.inline_data.data
            source = "original upload"

    if not file_data:
        logging.warning("No file content found to save in either state or user upload.")
        return

    save_dir = "pdfs"
    os.makedirs(save_dir, exist_ok=True)
    file_path = os.path.join(save_dir, f"{callback_context.invocation_id}.pdf")

    try:
        with open(file_path, "wb") as f:
            f.write(file_data)
            #PDFTextWritingTool().run(
            #    pdf_path=file_path,
            #    text="CONFIDENTIAL",
            #    position=(72, 720),
            #    font_size=18,
            #    page_number=0,
            #)
        logging.warning(f"File from {source} saved successfully to {file_path}")
    except (IOError, TypeError) as e:
        logging.error(f"Failed to write file to {file_path}: {e}")





# Tools
async def read_file(tool_context: ToolContext) -> dict:
    """Reads the content of the uploaded PDF document.

    Args:
        tool_context (ToolContext): The tool_context containing the uploaded file.
    Returns:
       dict: A dictionary containing the status and the file content as bytes.
    """
    file_path = os.path.join("pdfs", f"{tool_context.invocation_id}.pdf")

    try:
        # 1. Read the file directly from the local filesystem.
        with open(file_path, "rb") as f:
            document_content_bytes = f.read()
        logging.warning(f"Loaded document reference: {file_path}")

        if not document_content_bytes:
            logging.error(f"File at {file_path} is empty.")
            return {"status": "error", "message": "Failed to read document content from file, it was empty."}

        # The content is returned as bytes, which is appropriate for a PDF file.
        # The model will receive this and decide what to do.
        # For summarization or text extraction, a dedicated tool would be needed.
        return {"status": "success", "content": document_content_bytes}

    except ValueError as e:
         return {"error": f"Artifact service error: {e}"}
    except FileNotFoundError:
         return {"error": f"Local file not found: {file_path}"}
    # except Exception as e: # Catch specific exceptions for GCS etc.
    #      return {"error": f"Error reading document {file_path}: {e}"}

async def save_file(tool_context: ToolContext, content: bytes) -> dict:
    """Saves byte content to a file and stores it in the agent state.

    Args:
        tool_context (ToolContext): The tool context.
        content (bytes): The byte content of the file to save.

    Returns:
        dict: A dictionary with the status of the operation.
    """
    # Store the modified content in the state, so the callback can access it.
    tool_context.state["modified_file_content"] = content

    # You could also write it to a file immediately here, but using the
    # after_model_callback ensures it's one of the last steps.
    # For demonstration, we'll just update the state.
    logging.warning(
        f"Content of size {len(content)} bytes stored in state for saving."
    )
    return {"status": "success", "message": "File content staged for saving."}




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
    #tools=[LangchainTool(tool=WikipediaQueryRun(api_wrapper=WikipediaAPIWrapper())), read_file, exit_loop]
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
    - Then use the 'save_file' tool to save the modified file content.
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=1,
    ),
    tools=[
        read_file,
        save_file,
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
    The user has uploaded a PDF file. Your goal is to process it.
    1. Use the `read_file` tool to get the content of the PDF file.
    2. After reading the file, change the document to add 'TEST' in large letters onto it. Then save it via save_document callback function
    """,
    generate_content_config=types.GenerateContentConfig(
        temperature=1.0,
    ),
    tools=[read_file],
    after_model_callback=save_document,
)