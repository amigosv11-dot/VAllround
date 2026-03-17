# For reference on model card metadata, see the spec: https://github.com/huggingface/hub-docs/blob/main/modelcard.md?plain=1

# Doc / guide: https://huggingface.co/docs/hub/model-cards

## {{ card\_data }}

# Model Card for {{ model\_id | default("Model ID", true) }}

{{ model\_summary | default("", true) }}

## Model Details

### Model Description

{{ model\_description | default("", true) }}

- **Developed by:** {{ developers | default("[More Information Needed]", true)}}
- **Funded by [optional]:** {{ funded\_by | default("[More Information Needed]", true)}}
- **Shared by [optional]:** {{ shared\_by | default("[More Information Needed]", true)}}
- **Model type:** {{ model\_type | default("[More Information Needed]", true)}}
- **Language(s) (NLP):** {{ language | default("[More Information Needed]", true)}}
- **License:** {{ license | default("[More Information Needed]", true)}}
- **Finetuned from model [optional]:** {{ base\_model | default("[More Information Needed]", true)}}

### Model Sources [optional]

- **Repository:** {{ repo | default("[More Information Needed]", true)}}
- **Paper [optional]:** {{ paper | default("[More Information Needed]", true)}}
- **Demo [optional]:** {{ demo | default("[More Information Needed]", true)}}

## Uses

### Direct Use

{{ direct\_use | default("[More Information Needed]", true)}}

### Downstream Use [optional]

{{ downstream\_use | default("[More Information Needed]", true)}}

### Out-of-Scope Use

{{ out\_of\_scope\_use | default("[More Information Needed]", true)}}

## Bias, Risks, and Limitations

{{ bias\_risks\_limitations | default("[More Information Needed]", true)}}

### Recommendations

{{ bias\_recommendations | default("Users (both direct and downstream) should be made aware of the risks, biases and limitations of the model. More information needed for further recommendations.", true)}}

## How to Get Started with the Model

Use the code below to get started with the model.

{{ get\_started\_code | default("[More Information Needed]", true)}}

## Training Details

### Training Data

{{ training\_data | default("[More Information Needed]", true)}}

### Training Procedure

#### Preprocessing [optional]

{{ preprocessing | default("[More Information Needed]", true)}}

#### Training Hyperparameters

- **Training regime:** {{ training\_regime | default("[More Information Needed]", true)}}

#### Speeds, Sizes, Times [optional]

{{ speeds\_sizes\_times | default("[More Information Needed]", true)}}

## Evaluation

### Testing Data, Factors &amp; Metrics

#### Testing Data

{{ testing\_data | default("[More Information Needed]", true)}}

#### Factors

{{ testing\_factors | default("[More Information Needed]", true)}}

#### Metrics

{{ testing\_metrics | default("[More Information Needed]", true)}}

### Results

{{ results | default("[More Information Needed]", true)}}

#### Summary

{{ results\_summary | default("", true) }}

## Model Examination [optional]

{{ model\_examination | default("[More Information Needed]", true)}}

## Environmental Impact

Carbon emissions can be estimated using the [Machine Learning Impact calculator](https://mlco2.github.io/impact#compute) presented in [Lacoste et al. (2019)](https://arxiv.org/abs/1910.09700) .

- **Hardware Type:** {{ hardware\_type | default("[More Information Needed]", true)}}
- **Hours used:** {{ hours\_used | default("[More Information Needed]", true)}}
- **Cloud Provider:** {{ cloud\_provider | default("[More Information Needed]", true)}}
- **Compute Region:** {{ cloud\_region | default("[More Information Needed]", true)}}
- **Carbon Emitted:** {{ co2\_emitted | default("[More Information Needed]", true)}}

## Technical Specifications [optional]

### Model Architecture and Objective

{{ model\_specs | default("[More Information Needed]", true)}}

### Compute Infrastructure

{{ compute\_infrastructure | default("[More Information Needed]", true)}}

#### Hardware

{{ hardware\_requirements | default("[More Information Needed]", true)}}

#### Software

{{ software | default("[More Information Needed]", true)}}

## Citation [optional]

**BibTeX:**

{{ citation\_bibtex | default("[More Information Needed]", true)}}

**APA:**

{{ citation\_apa | default("[More Information Needed]", true)}}

## Glossary [optional]

{{ glossary | default("[More Information Needed]", true)}}

## More Information [optional]

{{ more\_information | default("[More Information Needed]", true)}}

## Model Card Authors [optional]

{{ model\_card\_authors | default("[More Information Needed]", true)}}

## Model Card Contact

{{ model\_card\_contact | default("[More Information Needed]", true)}}