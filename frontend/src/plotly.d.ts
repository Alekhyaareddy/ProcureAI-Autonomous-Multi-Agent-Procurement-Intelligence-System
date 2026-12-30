declare module "plotly.js-basic-dist-min" {
  const Plotly: {
    react: (element:HTMLDivElement,traces:object[],layout:object,config:object)=>Promise<unknown>;
    purge: (element:HTMLDivElement)=>void;
  };
  export default Plotly;
}
