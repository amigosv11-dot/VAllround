# For reference on dataset card metadata, see the spec: https://github.com/huggingface/hub-docs/blob/main/datasetcard.md?plain=1

# Doc / guide: https://huggingface.co/docs/hub/datasets-cards

## {{ card\_data }}

# Dataset Card for {{ pretty\_name | default("Dataset Name", true) }}

{{ dataset\_summary | default("", true) }}

## Dataset Details

### Dataset Description

{{ dataset\_description | default("", true) }}

- **Curated by:** {{ curators | default("[More Information Needed]", true)}}
- **Funded by [optional]:** {{ funded\_by | default("[More Information Needed]", true)}}
- **Shared by [optional]:** {{ shared\_by | default("[More Information Needed]", true)}}
- **Language(s) (NLP):** {{ language | default("[More Information Needed]", true)}}
- **License:** {{ license | default("[More Information Needed]", true)}}

### Dataset Sources [optional]

- **Repository:** {{ repo | default("[More Information Needed]", true)}}
- **Paper [optional]:** {{ paper | default("[More Information Needed]", true)}}
- **Demo [optional]:** {{ demo | default("[More Information Needed]", true)}}

## Uses

### Direct Use

{{ direct\_use | default("[More Information Needed]", true)}}

### Out-of-Scope Use

{{ out\_of\_scope\_use | default("[More Information Needed]", true)}}

## Dataset Structure

{{ dataset\_structure | default("[More Information Needed]", true)}}

## Dataset Creation

### Curation Rationale

{{ curation\_rationale\_section | default("[More Information Needed]", true)}}

### Source Data

#### Data Collection and Processing

{{ data\_collection\_and\_processing\_section | default("[More Information Needed]", true)}}

#### Who are the source data producers?

{{ source\_data\_producers\_section | default("[More Information Needed]", true)}}

### Annotations [optional]

#### Annotation process

{{ annotation\_process\_section | default("[More Information Needed]", true)}}

#### Who are the annotators?

{{ who\_are\_annotators\_section | default("[More Information Needed]", true)}}

#### Personal and Sensitive Information

{{ personal\_and\_sensitive\_information | default("[More Information Needed]", true)}}

## Bias, Risks, and Limitations

{{ bias\_risks\_limitations | default("[More Information Needed]", true)}}

### Recommendations

{{ bias\_recommendations | default("Users should be made aware of the risks, biases and limitations of the dataset. More information needed for further recommendations.", true)}}

## Citation [optional]

**BibTeX:**

{{ citation\_bibtex | default("[More Information Needed]", true)}}

**APA:**

{{ citation\_apa | default("[More Information Needed]", true)}}

## Glossary [optional]

{{ glossary | default("[More Information Needed]", true)}}

## More Information [optional]

{{ more\_information | default("[More Information Needed]", true)}}

## Dataset Card Authors [optional]

{{ dataset\_card\_authors | default("[More Information Needed]", true)}}

## Dataset Card Contact

{{ dataset\_card\_contact | default("[More Information Needed]", true)}}